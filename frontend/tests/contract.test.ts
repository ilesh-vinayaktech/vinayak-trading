import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { z } from "zod";
import {
  brokerAccountSchema,
  actionWorklistSchema,
  activitySchema,
  backtestPageSchema,
  backtestReportSchema,
  barsSchema,
  benchmarkDetailSchema,
  benchmarkListSchema,
  dashboardSchema,
  intelAllocationsSchema,
  intelAlphaSchema,
  intelFeaturesSchema,
  intelFunnelSchema,
  intelNotesSchema,
  intelOverviewSchema,
  intelProgressSchema,
  healthSchema,
  indicatorCatalogSchema,
  indicatorSeriesSchema,
  fundamentalsSchema,
  ratiosSchema,
  instrumentDetailSchema,
  instrumentSchema,
  auditSchema,
  inviteLinkSchema,
  inviteResultSchema,
  kiteConnectionSchema,
  kiteLoginSchema,
  kiteSystemSchema,
  costPreviewSchema,
  costSchedulesSchema,
  marketCalendarSchema,
  liveStatusSchema,
  forecastSchema,
  rangeForecastSchema,
  indexBarsSchema,
  industriesSchema,
  watchlistSchema,
  liveQuotesSchema,
  liveIndicesSchema,
  indexMembersSchema,
  stockNotesSchema,
  marketNewsSchema,
  screenerMetaSchema,
  screenerRunSchema,
  stockLevelsSchema,
  marketContextSchema,
  riseOddsSchema,
  riseOddsTopSchema,
  riseOddsLatestSchema,
  riseEffectSchema,
  holdSignalSchema,
  holdSignalLatestSchema,
  holdSignalTodaySchema,
  rankSignalSchema,
  rankSignalTodaySchema,
  stockScoreSchema,
  marketZoneSchema,
  sectorRotationSchema,
  paperAccountSchema,
  paperOrdersSchema,
  paperRunsSchema,
  regulatorySchema,
  riskStateSchema,
  paperSummarySchema,
  stageHistorySchema,
  strategiesSchema,
  liveSchema,
  studiesSchema,
  studyOptionsSchema,
  studyResultsSchema,
  studyVerdictSchema,
  studySchema,
  signalsSchema,
  myDashboardSchema,
  opsDashboardSchema,
  kiteUserSchema,
  idSchema,
  levelsSchema,
  loginSchema,
  noteListSchema,
  staffListSchema,
  tagListSchema,
  taskListSchema,
  ticketCreatedSchema,
  ticketDetailSchema,
  ticketListSchema,
  resetLinkSchema,
  userDetailSchema,
  userListSchema,
  meSchema,
  mfaEnrolSchema,
  recoverySchema,
  sessionListSchema,
} from "@/lib/schemas";

// Fixtures are the API's real responses, written by tests/integration/test_contract.py. If the API
// changes shape that test fails until they are regenerated, and this one fails until the UI schema
// follows - so the UI is checked against what the backend really sends, not against hand-made mocks.
const dir = join(__dirname, "contract");
const load = (name: string): unknown =>
  JSON.parse(readFileSync(join(dir, `${name}.json`), "utf8"));

const CASES: [string, z.ZodTypeAny][] = [
  ["health", healthSchema],
  ["dashboard", dashboardSchema],
  ["instrument_search", z.array(instrumentSchema)],
  ["instrument_detail", instrumentDetailSchema],
  ["instrument_fundamentals", fundamentalsSchema],
  ["instrument_ratios", ratiosSchema],
  ["bars_none", barsSchema],
  ["bars_split", barsSchema],
  ["bars_5m", barsSchema],
  ["auth_login", loginSchema],
  ["auth_mfa_required", loginSchema],
  ["auth_me", meSchema],
  ["auth_sessions", sessionListSchema],
  ["auth_mfa_enrol", mfaEnrolSchema],
  ["auth_mfa_confirm", recoverySchema],
  ["users_list", userListSchema],
  ["user_detail", userDetailSchema],
  ["user_invite", inviteResultSchema],
  ["user_invite_link", inviteLinkSchema],
  ["user_reset_link", resetLinkSchema],
  ["audit", auditSchema],
  ["notes", noteListSchema],
  ["tags", tagListSchema],
  ["staff", staffListSchema],
  ["tasks", taskListSchema],
  ["task_created", idSchema],
  ["tickets", ticketListSchema],
  ["ticket_created", ticketCreatedSchema],
  ["ticket_requester_view", ticketDetailSchema],
  ["ticket_staff_view", ticketDetailSchema],
  ["kite_connection_empty", kiteConnectionSchema],
  ["kite_connection", kiteConnectionSchema],
  ["kite_login", kiteLoginSchema],
  ["kite_complete", kiteUserSchema],
  ["kite_system", kiteSystemSchema],
  ["dashboard_me", myDashboardSchema],
  ["market_calendar", marketCalendarSchema],
  ["costs_schedules", costSchedulesSchema],
  ["costs_preview", costPreviewSchema],
  ["paper_account_none", paperAccountSchema],
  ["paper_account", paperAccountSchema],
  ["paper_summary", paperSummarySchema],
  ["paper_orders", paperOrdersSchema],
  ["paper_runs", paperRunsSchema],
  ["paper_live_status", liveStatusSchema],
  ["market_zone", marketZoneSchema],
  ["market_sectors", sectorRotationSchema],
  ["market_forecast", forecastSchema],
  ["market_range_forecast", rangeForecastSchema],
  ["market_index_bars", indexBarsSchema],
  ["market_news", marketNewsSchema],
  ["screener_meta", screenerMetaSchema],
  ["screener_run_empty", screenerRunSchema],
  ["market_score_unscored", stockScoreSchema],
  ["market_context", marketContextSchema],
  ["market_rise_odds", riseOddsSchema],
  ["market_rise_odds_unscored", riseOddsSchema],
  ["market_rise_odds_top", riseOddsTopSchema],
  ["market_rise_odds_bottom", riseOddsTopSchema],
  ["market_rise_odds_up", riseOddsSchema],
  ["market_rise_odds_top_up", riseOddsTopSchema],
  ["market_rise_odds_top_empty", riseOddsTopSchema],
  ["market_rise_odds_latest", riseOddsLatestSchema],
  ["market_rise_odds_effect", riseEffectSchema],
  ["market_hold_signal", holdSignalSchema],
  ["market_hold_signal_unscored", holdSignalSchema],
  ["market_hold_signal_latest", holdSignalLatestSchema],
  ["market_hold_signal_today", holdSignalTodaySchema],
  ["market_hold_signal_today_empty", holdSignalTodaySchema],
  ["market_rank_signal", rankSignalSchema],
  ["market_rank_signal_unscored", rankSignalSchema],
  ["market_rank_signal_today", rankSignalTodaySchema],
  ["market_rank_signal_today_empty", rankSignalTodaySchema],
  ["market_levels", stockLevelsSchema],
  ["market_industries", industriesSchema],
  ["market_watchlist", watchlistSchema],
  ["live_quotes", liveQuotesSchema],
  ["market_notes", stockNotesSchema],
  ["live_indices", liveIndicesSchema],
  ["market_index_members", indexMembersSchema],
  ["regulatory", regulatorySchema],
  ["risk_state", riskStateSchema],
  ["risk_state_paused", riskStateSchema],
  ["strategies", strategiesSchema],
  ["strategy_stage", stageHistorySchema],
  ["strategy_signals", signalsSchema],
  ["live", liveSchema],
  ["study_options", studyOptionsSchema],
  ["studies", studiesSchema],
  ["study", studySchema],
  ["study_results", studyResultsSchema],
  ["study_verdict_none", studyVerdictSchema],
  ["study_verdict_before_holdout", studyVerdictSchema],
  ["study_verdict", studyVerdictSchema],
  ["dashboard_operations", opsDashboardSchema],
  ["intel_overview", intelOverviewSchema],
  ["intel_progress", intelProgressSchema],
  ["intel_funnel", intelFunnelSchema],
  ["intel_features", intelFeaturesSchema],
  ["intel_alpha", intelAlphaSchema],
  ["intel_notes", intelNotesSchema],
  ["intel_allocations", intelAllocationsSchema],
  ["benchmark_list", benchmarkListSchema],
  ["benchmark_detail", benchmarkDetailSchema],
  ["benchmark_levels", levelsSchema],
  ["backtests", backtestPageSchema],
  ["backtest_report", backtestReportSchema],
  ["activity", activitySchema],
  ["corporate_action_review", actionWorklistSchema],
  ["indicator_catalog", indicatorCatalogSchema],
  ["indicator_series", indicatorSeriesSchema],
  ["broker_account", brokerAccountSchema],
];

describe("API contract", () => {
  it.each(CASES)(
    "the real %s response parses with the UI schema",
    (name, schema) => {
      const r = schema.safeParse(load(name));
      expect(
        r.success,
        r.success ? "" : JSON.stringify(r.error.issues[0]),
      ).toBe(true);
    },
  );

  it("the schemas are strict about what matters: a mangled response is rejected", () => {
    const bad = load("dashboard") as {
      benchmarks: { series: { gate?: unknown }[] };
    };
    delete (bad.benchmarks.series[0] as Record<string, unknown>)
      .technically_validated;
    expect(dashboardSchema.safeParse(bad).success).toBe(false);
    const levels = load("benchmark_levels") as Record<string, unknown>;
    delete levels.downsampled;
    expect(levelsSchema.safeParse(levels).success).toBe(false);
  });

  it("session outcomes keep existence, kind and hours apart and never assert a special kind", () => {
    const d = benchmarkDetailSchema.parse(load("benchmark_detail"));
    const rows = d.session_calendar?.this_series?.observed ?? [];
    expect(rows.length).toBeGreaterThan(0);
    for (const r of rows)
      expect(Object.keys(r)).toEqual(
        expect.arrayContaining(["existence", "kind", "hours"]),
      );
    expect(JSON.stringify(rows)).not.toMatch(/confirmed special/i);
  });

  it("freshness is judged by sessions, as the fixture's Sunday clock shows", () => {
    const f = dashboardSchema.parse(load("dashboard")).data.freshness;
    expect(f).not.toBeNull();
    expect(f?.expected_latest_session).toBe("2026-11-06"); // the Friday before the fixture's Sunday
    expect(f?.next_session).toBe("2026-11-09");
  });
});
