"""Neutral, informative Streamlit dashboard for the Insta Bay Marketing Engine."""

from __future__ import annotations

import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

import pandas as pd
import streamlit as st

from app.core.config import load_settings
from app.core.llm_client import LLMClientError, OfflineDemoLLMClient
from app.core.orchestrator import MarketingOrchestrator
from app.schemas.campaign import Campaign, ContentFormat
from app.schemas.content import ContentItem
from app.schemas.operations import ApprovalStatus, DataSourceType, PublishingStatus


def get_orchestrator(force_offline: bool = False) -> MarketingOrchestrator:
    """Initialize and return the MarketingOrchestrator using active settings."""
    settings = load_settings()
    llm_client = OfflineDemoLLMClient() if force_offline else None
    return MarketingOrchestrator(settings=settings, llm_client=llm_client)


def build_calendar_dataframe(campaign: Campaign) -> pd.DataFrame:
    """Convert campaign calendar items into a display-ready DataFrame."""
    rows = [
        {
            "Day": item.day_number,
            "Pillar": item.pillar,
            "Format": item.content_format.value.replace("_", " ").title(),
            "Audience": item.target_audience,
            "Objective": item.marketing_objective,
            "Content Idea": item.content_idea,
            "Suggested CTA": item.suggested_cta,
            "Posting Time": item.suggested_posting_time,
        }
        for item in campaign.calendar_items
    ]
    return pd.DataFrame(rows)


def _render_sidebar(orch: MarketingOrchestrator, campaigns: list[Campaign]) -> Campaign | None:
    """Render neutral sidebar for campaign selection and creation."""
    st.sidebar.header("Insta Bay Control Panel")
    mode_choice = st.sidebar.radio(
        "Execution Mode",
        options=["Auto (.env)", "Offline Demo Mode"],
        index=1 if st.session_state.get("force_offline", False) else 0,
        key="execution_mode_radio",
        help="Use Offline Demo Mode for deterministic zero-cost demos without a Gemini API key.",
    )
    new_force_offline = mode_choice == "Offline Demo Mode"
    if new_force_offline != st.session_state.get("force_offline", False):
        st.session_state["force_offline"] = new_force_offline
        st.rerun()

    mode_label = (
        "Offline Demo Mode"
        if orch.llm_client.mode == "offline_demo"
        else "Live Gemini API"
    )
    st.sidebar.caption(f"Active Engine: {mode_label} | Model: {orch.settings.gemini_model}")
    st.sidebar.caption(f"Database: {orch.settings.database_path.name}")

    st.sidebar.divider()
    st.sidebar.subheader("Create New Campaign")

    prefill_insights = st.session_state.get("next_campaign_insights", [])
    with st.sidebar.form("create_campaign_form"):
        name = st.text_input("Campaign Name", value="Red Sea Autumn Sanctuary")
        objective = st.text_area(
            "Campaign Objective",
            value="Grow saves and direct inquiries across Red Sea reef and spa pillars.",
        )
        audience = st.selectbox(
            "Primary Target Audience",
            options=["All Segments"] + [seg.name for seg in orch.brand.audience_segments],
        )
        duration = st.slider("Duration (Days)", min_value=3, max_value=7, value=7)
        use_insights = st.checkbox(
            f"Apply Optimization Insights ({len(prefill_insights)} loaded)",
            value=bool(prefill_insights),
        )
        submitted = st.form_submit_button("Run Campaign Pipeline")

    if submitted:
        insights_to_use = prefill_insights if use_insights else []
        try:
            with st.spinner("Planning calendar, generating bilingual assets, validating, and evaluating..."):
                result = orch.run_campaign_pipeline(
                    name=name,
                    objective=objective,
                    target_audience=audience,
                    duration_days=duration,
                    optimization_insights=insights_to_use,
                )
            st.session_state["selected_campaign_id"] = result.campaign.campaign_id
            st.sidebar.success(f"Created campaign '{result.campaign.name}' ({len(result.outcomes)} assets).")
            st.rerun()
        except LLMClientError as exc:
            st.sidebar.error(
                f"LLM request failed: {exc}\n\n"
                "Check `GEMINI_API_KEY` and `GEMINI_MODEL` in `.env`, or switch Execution Mode above to **Offline Demo Mode**."
            )

    campaigns = orch.repo.list_campaigns()
    if not campaigns:
        return None

    st.sidebar.divider()
    st.sidebar.subheader("Select Campaign")
    campaign_map = {f"{c.name} ({c.campaign_id})": c for c in campaigns}
    labels = list(campaign_map.keys())
    default_idx = 0
    selected_id = st.session_state.get("selected_campaign_id")
    if selected_id:
        for idx, c in enumerate(campaigns):
            if c.campaign_id == selected_id:
                default_idx = idx
                break

    chosen_label = st.sidebar.selectbox("Active Campaign", options=labels, index=default_idx)
    return campaign_map[chosen_label]


def _render_overview_tab(
    orch: MarketingOrchestrator,
    campaign: Campaign,
    items: list[ContentItem],
) -> None:
    """Render high-level campaign KPIs and weekly calendar table."""
    st.subheader(f"Campaign: {campaign.name}")
    st.write(f"**Objective:** {campaign.objective} | **Target Audience:** {campaign.target_audience}")
    if campaign.optimization_context:
        st.info("Optimization insights applied: " + " | ".join(campaign.optimization_context))

    eval_scores = []
    approved_count = 0
    published_count = 0
    for item in items:
        ev = orch.repo.get_latest_evaluation(item.content_id)
        if ev is not None:
            eval_scores.append(ev.scores.average_score)
        if orch.approval_manager.is_approved(item.content_id):
            approved_count += 1
        pub = orch.repo.get_latest_publishing_result(item.content_id)
        if pub is not None and pub.status == PublishingStatus.PUBLISHED:
            published_count += 1

    avg_eval = round(sum(eval_scores) / len(eval_scores), 2) if eval_scores else 0.0
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("Planned Assets", len(items))
    col2.metric("Human Approved", approved_count)
    col3.metric("Mock Published", published_count)
    col4.metric("Avg Eval Score (1-5)", avg_eval)

    st.divider()
    st.subheader("Weekly Content Calendar")
    df_cal = build_calendar_dataframe(campaign)
    st.dataframe(df_cal, use_container_width=True, hide_index=True)


def _render_review_tab(orch: MarketingOrchestrator, items: list[ContentItem]) -> None:
    """Render bilingual preview, validation/evaluation details, approval controls, and publisher."""
    if not items:
        st.info("No generated content items found for this campaign.")
        return

    item_labels = {
        f"Day {it.day_number} | {it.content_format.value.upper()} | {it.pillar} [{it.status.value}]": it
        for it in items
    }
    selected_label = st.selectbox("Select Content Asset to Review", options=list(item_labels.keys()))
    item = item_labels[selected_label]

    st.divider()
    meta_col1, meta_col2, meta_col3, meta_col4 = st.columns(4)
    meta_col1.metric("Status", item.status.value.replace("_", " ").title())
    meta_col2.metric("Revisions Used", item.revision_count)
    meta_col3.metric("Latency (ms)", round(item.generation_latency_ms, 1))
    meta_col4.metric("Mode", item.llm_mode)

    cap_col1, cap_col2 = st.columns(2)
    with cap_col1:
        st.markdown("#### English Caption")
        st.write(item.post.english_caption)
        st.markdown(f"**CTA:** {item.post.cta}")
    with cap_col2:
        st.markdown("#### Arabic Caption (Natural Adaptation)")
        st.markdown(
            f"<div dir='rtl' style='text-align: right; line-height: 1.7;'>{item.post.arabic_caption}</div>",
            unsafe_allow_html=True,
        )

    st.markdown(f"**Hashtags:** {' '.join(item.post.hashtags)}")
    st.markdown(f"**Visual Brief:** {item.post.visual_brief}")

    if item.content_format == ContentFormat.REEL and item.reel_storyboard is not None:
        st.divider()
        st.markdown("#### Reel Storyboard")
        sb = item.reel_storyboard
        st.write(
            f"**Hook:** {sb.hook} | **Duration:** {sb.suggested_duration_seconds}s | "
            f"**Audio:** {sb.audio_mood}"
        )
        scene_rows = [
            {
                "Scene": s.scene_number,
                "Sec": s.duration_seconds,
                "Visual": s.visual_description,
                "Arabic Voiceover": s.arabic_voiceover,
                "English Voiceover": s.english_voiceover,
                "Text Overlay": s.text_overlay,
                "Editing Notes": s.editing_notes,
            }
            for s in sb.scenes
        ]
        st.dataframe(pd.DataFrame(scene_rows), use_container_width=True, hide_index=True)

    st.divider()
    val_col, eval_col = st.columns(2)
    with val_col:
        st.markdown("#### Deterministic Validation")
        val_res = orch.validator.validate(item, orch.brand)
        if val_res.is_valid:
            st.success("Passed all structural and brand guardrail checks.")
        else:
            st.error("Validation Errors: " + "; ".join(val_res.errors))
        if val_res.warnings:
            st.warning("Warnings: " + "; ".join(val_res.warnings))

    with eval_col:
        st.markdown("#### LLM Quality Evaluation (1-5 Scale)")
        evaluation = orch.repo.get_latest_evaluation(item.content_id)
        if evaluation is None:
            st.info("No LLM evaluation recorded.")
        else:
            scores_dict = evaluation.scores.model_dump()
            score_rows = [
                {
                    "Dimension": k.replace("_", " ").title(),
                    "Score": v,
                    "Notes": evaluation.score_explanations.get(k, ""),
                }
                for k, v in scores_dict.items()
            ]
            st.dataframe(pd.DataFrame(score_rows), use_container_width=True, hide_index=True)
            st.caption(
                f"Average: {evaluation.scores.average_score} / 5.0 "
                f"(Threshold: {evaluation.pass_threshold}) | Recommendation: {evaluation.recommendation.value.upper()}"
            )

    st.divider()
    app_col, pub_col = st.columns(2)
    with app_col:
        st.markdown("#### Human Approval Gate")
        latest_approval = orch.repo.get_latest_approval(item.content_id)
        if latest_approval:
            st.caption(
                f"Latest decision: **{latest_approval.status.value.upper()}** "
                f"by `{latest_approval.reviewer}` | Notes: {latest_approval.feedback or 'None'}"
            )
        reviewer = st.text_input("Reviewer Name", value="marketing_lead", key=f"rev_{item.content_id}")
        feedback = st.text_input("Approval Notes (optional)", value="", key=f"fb_{item.content_id}")

        b1, b2, b3 = st.columns(3)
        if b1.button("Approve", key=f"app_{item.content_id}"):
            orch.approve_content(item.content_id, ApprovalStatus.APPROVED, reviewer, feedback)
            st.rerun()
        if b2.button("Request Revision", key=f"req_{item.content_id}"):
            orch.approve_content(item.content_id, ApprovalStatus.REVISION_REQUESTED, reviewer, feedback)
            st.rerun()
        if b3.button("Reject", key=f"rej_{item.content_id}"):
            orch.approve_content(item.content_id, ApprovalStatus.REJECTED, reviewer, feedback)
            st.rerun()

    with pub_col:
        st.markdown("#### Mock Instagram Publisher")
        pub_res = orch.repo.get_latest_publishing_result(item.content_id)
        if pub_res:
            st.write(f"**Status:** {pub_res.status.value.upper()} (Mock: {pub_res.is_mock})")
            if pub_res.media_id:
                st.write(f"**Mock Media ID:** `{pub_res.media_id}`")
            if pub_res.error_message:
                st.warning(pub_res.error_message)

        if st.button("Publish via Mock Adapter", key=f"pub_{item.content_id}"):
            result = orch.publish_content(item.content_id)
            if result.status == PublishingStatus.PUBLISHED:
                st.success(f"Mock published: {result.media_id}")
            else:
                st.error(result.error_message or "Publishing blocked.")
            st.rerun()


def _render_analytics_tab(orch: MarketingOrchestrator, campaign: Campaign) -> None:
    """Render engagement analytics and rule-based optimization loop."""
    st.subheader("Engagement Analytics & Optimization Loop")
    if st.button("Generate / Refresh Synthetic Engagement Metrics"):
        orch.simulate_and_analyze_campaign(campaign.campaign_id)
        st.rerun()

    metrics = orch.repo.list_metrics_for_campaign(campaign.campaign_id)
    if not metrics:
        st.info("No engagement metrics recorded yet. Click above to run the synthetic simulation.")
        return

    summary = orch.analytics_engine.analyze(metrics)
    if DataSourceType.SYNTHETIC in summary.data_sources_present:
        st.warning(
            "SIMULATED DATA NOTICE: Metrics shown below are generated with a fixed random seed "
            "(random_state=42) for pipeline demonstration and do not represent live Instagram results."
        )

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Analyzed Items", summary.total_items)
    c2.metric("Avg Reach", int(summary.average_reach))
    c3.metric("Avg Engagement Rate", f"{summary.average_engagement_rate}%")
    c4.metric("Avg Save Rate", f"{summary.average_save_rate}%")

    col_p, col_f = st.columns(2)
    with col_p:
        st.markdown("#### Performance by Content Pillar")
        df_p = pd.DataFrame.from_dict(summary.by_pillar, orient="index")
        st.dataframe(df_p, use_container_width=True)
        st.bar_chart(df_p[["avg_engagement_rate", "avg_save_rate"]])

    with col_f:
        st.markdown("#### Performance by Format")
        df_f = pd.DataFrame.from_dict(summary.by_format, orient="index")
        st.dataframe(df_f, use_container_width=True)
        st.bar_chart(df_f[["avg_engagement_rate", "avg_save_rate"]])

    rec = orch.repo.get_latest_optimization(campaign.campaign_id)
    if rec is not None:
        st.divider()
        st.markdown("#### Optimization Recommendations for Next Campaign")
        st.write(f"**Rationale:** {rec.rationale}")
        st.write(
            f"**Top Pillar:** {rec.top_performing_pillar} | "
            f"**Experimentation Reserve:** {rec.experimentation_reserve_pct}%"
        )
        for action in rec.action_items:
            st.markdown(f"- {action}")

        if st.button("Load Recommendations into Next Campaign Form"):
            st.session_state["next_campaign_insights"] = rec.action_items
            st.success("Loaded recommendations into sidebar 'Create New Campaign' form.")


def _render_brand_tab(orch: MarketingOrchestrator) -> None:
    """Display the validated Insta Bay brand specification."""
    brand = orch.brand
    st.subheader(f"{brand.brand_name} — {brand.location}")
    st.write(f"**Positioning:** {brand.positioning}")
    st.write(f"**Mission:** {brand.mission}")
    st.write(f"**Posting Cadence:** {brand.posting_cadence}")

    st.markdown("#### Content Pillars")
    pillar_df = pd.DataFrame([p.model_dump() for p in brand.content_pillars])
    st.dataframe(pillar_df, use_container_width=True, hide_index=True)

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### Language Guidelines")
        st.write(f"**Arabic Register:** {brand.language_guidelines.arabic_register}")
        st.write(f"**English Register:** {brand.language_guidelines.english_register}")
        st.write(f"**Translation Policy:** {brand.language_guidelines.translation_policy}")
    with c2:
        st.markdown("#### Factual Constraints & Guardrails")
        for item in brand.factual_constraints:
            st.markdown(f"- {item}")
        st.markdown("**Avoid:** " + ", ".join(brand.words_and_claims_to_avoid))


def main() -> None:
    """Run the Streamlit dashboard application."""
    st.set_page_config(
        page_title="Insta Bay Marketing Engine",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.title("Insta Bay — Agentic Instagram Marketing Engine")
    st.caption("Bilingual (Arabic / English) Campaign Planning, Quality Gate, Human Approval & Optimization")

    orch = get_orchestrator(force_offline=bool(st.session_state.get("force_offline", False)))
    campaigns = orch.repo.list_campaigns()
    active_campaign = _render_sidebar(orch, campaigns)

    if active_campaign is None:
        st.info("No campaigns in database yet. Use 'Run Campaign Pipeline' in the left sidebar to start.")
        _render_brand_tab(orch)
        return

    items = orch.repo.list_content_for_campaign(active_campaign.campaign_id)
    tab_overview, tab_review, tab_analytics, tab_brand = st.tabs(
        ["Campaign & Calendar", "Content Review & Approval", "Analytics & Optimizer", "Brand Identity"]
    )
    with tab_overview:
        _render_overview_tab(orch, active_campaign, items)
    with tab_review:
        _render_review_tab(orch, items)
    with tab_analytics:
        _render_analytics_tab(orch, active_campaign)
    with tab_brand:
        _render_brand_tab(orch)


if __name__ == "__main__":
    main()
