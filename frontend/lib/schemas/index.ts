import { z } from "zod";

// Response schemas for the read-only research API. Prices and levels stay strings: the UI shows
// what the backend returned and never recomputes adjustments, eligibility or metrics.

export const healthSchema = z.object({ api: z.string(), database: z.string(), redis: z.string() });

const ingestionRow = z.object({
  id: z.number(),
  source: z.string(),
  dataset: z.string(),
  partition: z.string(),
  status: z.string(),
  at: z.string(),
});

const page = <T extends z.ZodTypeAny>(item: T) =>
  z.object({ items: z.array(item), total: z.number(), limit: z.number(), offset: z.number() });

export const seriesStatusSchema = z.object({
  id: z.number(),
  name: z.string(),
  return_type: z.string(),
  ingested: z.boolean(),
  technically_validated: z.boolean(),
  research_eligible_daily: z.boolean(),
  research_eligible_intraday: z.boolean(),
  benchmark_gate_eligible: z.boolean(),
  eligibility_state: z.string(),
});

const jobRun = z.object({ started_at: z.string(), finished_at: z.string(), status: z.enum(["ok", "failed", "skipped"]), attempts: z.number(), detail: z.string() });
const scheduledJob = z.object({ name: z.string(), description: z.string(), calendar: z.string(), last_run: jobRun.nullable(), last_success_at: z.string().nullable() });
export type ScheduledJob = z.infer<typeof scheduledJob>;

export const dashboardSchema = z.object({
  platform: z.object({ status: z.enum(["OK", "ATTENTION", "DOWN"]), reasons: z.array(z.object({ level: z.enum(["attention", "down"]), text: z.string() })) }),
  scorecards: z.object({ platform_correctness: z.object({ status: z.enum(["OK", "ATTENTION", "FAIL", "INCOMPLETE"]), items: z.array(z.object({ name: z.string(), status: z.enum(["PASS", "WARN", "FAIL", "UNKNOWN"]), detail: z.string() })) }), strategy_validity: z.object({ status: z.enum(["OK", "ATTENTION", "FAIL", "INCOMPLETE"]), items: z.array(z.object({ name: z.string(), status: z.enum(["PASS", "WARN", "FAIL", "UNKNOWN"]), detail: z.string() })) }), operational_reliability: z.object({ status: z.enum(["OK", "ATTENTION", "FAIL", "INCOMPLETE"]), items: z.array(z.object({ name: z.string(), status: z.enum(["PASS", "WARN", "FAIL", "UNKNOWN"]), detail: z.string() })) }) }).optional(),
  data: z.object({
    bars: z.number(),
    instruments_with_bars: z.number(),
    first_date: z.string().nullable(),
    last_date: z.string().nullable(),
    bars_on_last_date: z.number(),
    bars_on_previous_date: z.number().nullable(),
    partitions: z.record(z.string(), z.number()),
    quarantined_partitions: z.array(z.string()),
    instruments: z.record(z.string(), z.number()),
    freshness: z
      .object({
        latest_bar_session: z.string(),
        expected_latest_session: z.string(),
        next_session: z.string(),
        sessions_behind: z.number(),
        status: z.enum(["CURRENT", "BEHIND"]),
        basis: z.string(),
      })
      .nullable(),
  }),
  benchmarks: z.object({
    release: z.string().nullable(),
    gate: z.string(),
    series: z.array(seriesStatusSchema),
  }),
  corporate_actions: z.object({
    actions_by_status: z.record(z.string(), z.number()),
    resolutions_by_status: z.record(z.string(), z.number()),
    total_events: z.number(),
    verified: z.number(),
    pending_review: z.number(),
    review_without_any_resolution: z.number(),
    provisional_adjustments: z.number(),
    no_adjustment_verified: z.number(),
    ignored_with_reason: z.number(),
  }),
  research: z.object({
    backtests: z.number(),
    experiments: z.number(),
    validation_reports: z.number(),
    validation_reports_passed: z.number(),
    latest_run: z
      .object({
        run_id: z.number(),
        strategy_id: z.string(),
        created_at: z.string(),
        accounting_complete: z.boolean(),
        ledger_reconciled: z.boolean(),
      })
      .nullable(),
  }),
  strategies: z.object({ persisted: z.boolean(), note: z.string() }),
  system: z.object({
    database: z.string(),
    redis: z.string(),
    api: z.string(),
    recent_ingestion: z.array(ingestionRow),
  }),
  jobs: z.array(scheduledJob),
});

export const instrumentSchema = z.object({
  id: z.number(),
  symbol: z.string(),
  isin: z.string().nullable(),
  name: z.string().nullable(),
  status: z.string(),
  listed_on: z.string().nullable(),
  delisted_on: z.string().nullable(),
});

export const actionSchema = z.object({
  ex_date: z.string(),
  kind: z.string(),
  status: z.string(),
  num: z.string().nullable(),
  den: z.string().nullable(),
  amount: z.string().nullable(),
  subject: z.string().nullable(),
});

export const instrumentDetailSchema = instrumentSchema.extend({
  bars: z.object({ first: z.string().nullable(), last: z.string().nullable(), count: z.number() }),
  actions: z.array(actionSchema),
  upcoming: z.array(actionSchema),
});

const figures = z.record(z.string(), z.string());
export const fundamentalsSchema = z.object({
  instrument_id: z.number(),
  symbol: z.string(),
  bases: z.array(z.string()),
  basis: z.string().nullable(),
  periods: z.array(
    z.object({
      period_start: z.string(),
      period_end: z.string(),
      filed_at: z.string(),
      audited: z.boolean(),
      bank: z.boolean(),
      rounding: z.string(),
      quarter: figures,
      ytd: figures,
      instant: figures,
    }),
  ),
});

export const ratiosSchema = z.object({
  instrument_id: z.number(),
  symbol: z.string(),
  bases: z.array(z.string()),
  basis: z.string().nullable(),
  bank: z.boolean(),
  latest_period: z.string().nullable(),
  price: z.object({ value: z.string(), date: z.string().nullable() }).nullable(),
  ratios: z.array(
    z.object({
      key: z.string(),
      label: z.string(),
      group: z.enum(["valuation", "profitability", "growth", "strength", "efficiency", "cash"]),
      unit: z.enum(["pct", "x", "days", "inr", "crore"]),
      meaning: z.string(),
      formula: z.string(),
      better: z.enum(["high", "low"]).nullable(),
      value: z.string().nullable(),
      note: z.string().nullable(),
      as_of: z.string().nullable(),
      reading: z.enum(["good", "ok", "weak"]).nullable(),
      reading_basis: z.enum(["rule", "own_past"]).nullable(),
      year_ago: z.string().nullable(),
      history: z.array(z.object({ period_end: z.string(), value: z.string().nullable() })),
    }),
  ),
});

const eventRef = z.object({ kind: z.string(), ex_date: z.string() });

export const TIMEFRAMES = ["1m", "3m", "5m", "10m", "15m", "30m", "45m", "1h", "2h", "3h", "4h", "1d", "1w", "1mo"] as const;
export type Timeframe = (typeof TIMEFRAMES)[number];

export const barsSchema = z.object({
  adjust: z.enum(["none", "split", "total_return"]),
  timeframe: z.enum(TIMEFRAMES),
  adjustment_version: z.string(),
  clean: z.boolean(),
  source: z.enum(["kite", "nse"]).optional(), // where the daily prices came from (minute bars are always Kite)
  bars: z.array(
    z.object({
      date: z.string(), // the IST trading day
      time: z.number().optional(), // intraday bars only: UTC epoch seconds of the bar open
      open: z.string(),
      high: z.string(),
      low: z.string(),
      close: z.string(),
      volume: z.string(),
      factor: z.string(),
      instrument_id: z.number().optional(), // the instrument that traded the bar (differs across an ISIN change)
    }),
  ),
  unapplied: z.array(eventRef),
  provisional: z.array(eventRef),
});

/** Candles of one index for the index page's chart: the stock charts' bar shape (no volume: every bar says 0), the daily extent, and where intraday history begins. */
export const indexBarsSchema = z.object({
  symbol: z.string(),
  exchange: z.string(),
  timeframe: z.enum(TIMEFRAMES),
  first: z.string(), // first and last day of the index's daily candles
  last: z.string(),
  intraday_first: z.string().nullable(), // the first day with stored minutes; none until the live feed has followed the index
  bars: barsSchema.shape.bars,
});
export type IndexBars = z.infer<typeof indexBarsSchema>;

const uses = z.record(z.string(), z.object({ eligible: z.boolean(), blockers: z.array(z.string()) }));

export const eligibilitySchema = z.object({
  series: z.string(),
  state: z.string(),
  uses,
  disclosed_check_findings: z.record(z.string(), z.string()).optional(),
});

export const benchmarkSummarySchema = z.object({
  id: z.number(),
  name: z.string(),
  index_symbol: z.string(),
  return_type: z.string(),
  methodology_version: z.string(),
  first: z.string().nullable(),
  last: z.string().nullable(),
  observations: z.number(),
  dataset_hash: z.string(),
  eligibility: eligibilitySchema.nullable(),
});

export const benchmarkListSchema = z.object({
  release: z.string().nullable(),
  gate: z.string(),
  benchmarks: z.array(benchmarkSummarySchema),
});

export const findingSchema = z.object({
  id: z.string(),
  title: z.string(),
  severity: z.string(),
  status: z.string(),
  category: z.string(),
  detail: z.string(),
  blocks: z.array(z.string()),
});

export const validationSchema = z.object({
  validation_id: z.number(),
  created_at: z.string(),
  passed: z.boolean(),
  covers_current_dataset: z.boolean(),
  report_version: z.string(),
  technical_validation_passed: z.boolean(),
  check_states: z.record(z.string(), z.string()).nullable(),
  owner_accepted_findings: z.array(z.object({ check: z.string(), state: z.string(), label: z.string() })),
  unresolved: z.array(z.string()),
});

// One audit outcome: what it means and what it establishes. Existence, kind and hours are separate
// facts; a missing-value outcome carries no session properties.
export const outcomeSchema = z.object({
  code: z.string(),
  count: z.number(),
  label: z.string(),
  existence: z.string().nullable(),
  kind: z.string().nullable(),
  hours: z.string().nullable(),
});

export const benchmarkDetailSchema = benchmarkSummarySchema.extend({
  release: z.string().nullable(),
  gate: z.string(),
  findings: z.array(findingSchema),
  validations: z.array(validationSchema),
  session_calendar: z
    .object({
      calendar_version: z.record(z.string(), z.unknown()),
      evidence: z.array(z.string()),
      all_series: z.array(outcomeSchema),
      this_series: z
        .object({
          series: z.string(),
          observed: z.array(outcomeSchema),
          missing: z.array(outcomeSchema),
        })
        .nullable(),
      listed_special_sessions: z
        .object({
          listed_sessions: z.number(),
          kind: z.record(z.string(), z.number()),
          opening_time: z.record(z.string(), z.number()),
          closing_time: z.record(z.string(), z.number()),
        })
        .nullable(),
      historical_session_hours: z.string(),
    })
    .nullable(),
  instrument_level_blocked_dates: z.array(z.string()),
});

export const levelsSchema = z.object({
  levels: z.array(z.object({ date: z.string(), level: z.string() })),
  total_observations: z.number(),
  returned: z.number(),
  downsampled: z.boolean(),
  method: z.string(),
});

export const backtestRowSchema = z.object({
  run_id: z.number(),
  strategy_id: z.string(),
  strategy_version: z.string(),
  reader_mode: z.string(),
  created_at: z.string(),
  metrics: z.record(z.string(), z.unknown()),
  accounting_complete: z.boolean(),
  ledger_reconciled: z.boolean(),
  result_hash: z.string(),
  label: z.string().nullable(),
  study: z.object({ experiment_id: z.number(), name: z.string() }).nullable(),
});

export const backtestPageSchema = page(backtestRowSchema);

export const activitySchema = z.object({
  ingestion: page(ingestionRow),
  validations: z.array(
    z.object({
      benchmark_id: z.number(),
      name: z.string(),
      latest: validationSchema.nullable(),
    }),
  ),
  backtests: z.array(backtestRowSchema),
  jobs: z.object({ persisted: z.boolean(), note: z.string() }),
});

const indicatorParam = z.object({
  key: z.string(),
  label: z.string(),
  default: z.string(),
  min: z.string(),
  max: z.string(),
  integer: z.boolean(),
});
const indicatorOutput = z.object({ key: z.string(), label: z.string(), kind: z.enum(["line", "histogram", "dots", "buy", "sell"]), color: z.string() });

export const indicatorCatalogSchema = z.object({
  indicators: z.array(
    z.object({
      name: z.string(),
      label: z.string(),
      group: z.string(),
      pane: z.enum(["overlay", "pane"]),
      description: z.string(),
      params: z.array(indicatorParam),
      outputs: z.array(indicatorOutput),
      levels: z.array(z.string()),
    }),
  ),
});

export const indicatorSeriesSchema = z.object({
  adjust: z.enum(["none", "split", "total_return"]),
  adjustment_version: z.string(),
  dates: z.array(z.string()),
  times: z.array(z.number()).optional(), // intraday only: UTC epoch seconds of each bar open
  indicators: z.array(
    z.object({
      spec: z.string(),
      name: z.string(),
      label: z.string(),
      pane: z.enum(["overlay", "pane"]),
      params: z.record(z.string(), z.string()),
      levels: z.array(z.string()),
      outputs: z.array(indicatorOutput.extend({ values: z.array(z.string().nullable()) })),
    }),
  ),
});

export type IndicatorDef = z.infer<typeof indicatorCatalogSchema>["indicators"][number];
export type IndicatorResult = z.infer<typeof indicatorSeriesSchema>["indicators"][number];
export type IndicatorSeries = z.infer<typeof indicatorSeriesSchema>;

export type Dashboard = z.infer<typeof dashboardSchema>;
export type Instrument = z.infer<typeof instrumentSchema>;
export type Fundamentals = z.infer<typeof fundamentalsSchema>;
export type Ratios = z.infer<typeof ratiosSchema>;
export type InstrumentDetail = z.infer<typeof instrumentDetailSchema>;
export type Bars = z.infer<typeof barsSchema>;
export type BenchmarkSummary = z.infer<typeof benchmarkSummarySchema>;
export type BenchmarkDetail = z.infer<typeof benchmarkDetailSchema>;
export type Finding = z.infer<typeof findingSchema>;
export type BacktestRow = z.infer<typeof backtestRowSchema>;
export type Outcome = z.infer<typeof outcomeSchema>;
export type Levels = z.infer<typeof levelsSchema>;
export type Activity = z.infer<typeof activitySchema>;
export type IngestionRow = Activity["ingestion"]["items"][number];
export type Adjust = Bars["adjust"];

const reviewOption = z.object({
  value: z.string(),
  label: z.string(),
  needs_date: z.boolean(),
  date_label: z.string().optional(),
  has_end: z.boolean().optional(),
  needs_evidence: z.boolean().optional(),
});
const reviewDecision = z.object({
  decision_id: z.number(),
  decision: z.string(),
  effective_date: z.string().nullable(),
  effective_to: z.string().nullable(),
  evidence_ref: z.string(),
  note: z.string(),
  reviewer: z.string(),
  decided_at: z.string(),
});
export const reviewListSchema = z.object({
  writes_enabled: z.boolean(),
  total: z.number(),
  decided: z.number(),
  items: z.array(
    z.object({
      id: z.string(),
      kind: z.string(),
      title: z.string(),
      question: z.string(),
      category: z.string(),
      context: z.record(z.string(), z.string()),
      leads: z.array(z.string()),
      options: z.array(reviewOption),
      latest: reviewDecision.nullable(),
    }),
  ),
});
export const reviewHistorySchema = z.array(reviewDecision);
export type ReviewItem = z.infer<typeof reviewListSchema>["items"][number];
export type ReviewDecision = z.infer<typeof reviewDecision>;
export type ReviewDraft = { decision: string; reviewer: string; effective_date?: string; effective_to?: string; evidence_ref: string; note: string };


// ---- portal: sign-in and the signed-in user ------------------------------------------------------------------------
export const userSchema = z.object({
  id: z.string(),
  email: z.string(),
  name: z.string(),
  role: z.enum(["ADMIN", "OPERATOR", "TRADER", "VIEWER"]),
  permissions: z.array(z.string()),
  mfa_enabled: z.boolean(),
  enrolment_required: z.boolean(), // an admin/operator who has not set up a second factor yet
  must_change_password: z.boolean(),
  locked: z.boolean().default(false), // under the fingerprint lock: nothing is served until the phone unlocks it (an older answer without it is not locked)
});
/** A session under the lock answers with only who it is for. It becomes a User with no permissions, so nothing in the console shows or allows anything. */
const lockedUserSchema = z
  .object({ id: z.string(), name: z.string(), locked: z.literal(true) })
  .transform((u) => ({ ...u, email: "", role: "VIEWER" as const, permissions: [] as string[], mfa_enabled: false, enrolment_required: false, must_change_password: false }));
export const meSchema = z.object({ user: z.union([userSchema, lockedUserSchema]) });
export const loginSchema = z.union([z.object({ mfa_required: z.literal(true) }), meSchema]);
export const telegramSchema = z.object({ enabled: z.boolean(), linked: z.boolean() });
export const telegramLinkSchema = z.object({ url: z.string() });
export const okSchema = z.object({ ok: z.boolean() });
export const LOCK_CHOICES = [
  [120, "As soon as I leave the app"],
  [300, "After 5 minutes away"],
  [900, "After 15 minutes away"],
  [3600, "After 1 hour away"],
] as const;
export const lockStatusSchema = z.object({
  passkeys: z.array(z.object({ id: z.string(), label: z.string(), created_at: z.string(), last_used_at: z.string().nullable() })),
  lock: z.object({ enabled: z.boolean(), after_s: z.number().nullable() }),
  choices: z.array(z.number()),
});
export type LockStatus = z.infer<typeof lockStatusSchema>;
/** WebAuthn options are handed to the browser as they came; the server's library produced them. */
export const webauthnOptionsSchema = z.record(z.string(), z.unknown());
export const mfaEnrolSchema = z.object({ secret: z.string(), uri: z.string() });
export const recoverySchema = z.object({ recovery_codes: z.array(z.string()) });
export const sessionListSchema = z.object({
  sessions: z.array(
    z.object({
      session_id: z.string(),
      created_at: z.string(),
      last_seen_at: z.string(),
      expires_at: z.string(),
      ip: z.string().nullable(),
      user_agent: z.string().nullable(),
      current: z.boolean(),
    }),
  ),
});
export type User = z.infer<typeof userSchema>;
export type SessionRow = z.infer<typeof sessionListSchema>["sessions"][number];


// ---- portal: user administration and the audit trail ---------------------------------------------------------------
export const ROLES = ["ADMIN", "OPERATOR", "TRADER", "VIEWER"] as const;
export const STATUSES = ["INVITED", "ACTIVE", "SUSPENDED", "DISABLED"] as const;
export const userRowSchema = z.object({
  id: z.string(),
  email: z.string(),
  name: z.string(),
  role: z.enum(ROLES),
  status: z.enum(STATUSES),
  mfa_enabled: z.boolean(),
  last_login_at: z.string().nullable(),
  created_at: z.string(),
  tags: z.array(z.string()),
});
export const userListSchema = z.object({ total: z.number(), items: z.array(userRowSchema) });
export const userDetailSchema = userRowSchema.extend({
  must_change_password: z.boolean(),
  password_changed_at: z.string().nullable(),
  created_by: z.string().nullable(),
  recovery_codes_left: z.number(),
  active_sessions: z.number(),
});
export const inviteResultSchema = z.object({ id: z.string(), invite_url: z.string() });
export const inviteLinkSchema = z.object({ invite_url: z.string() });
export const resetLinkSchema = z.object({ reset_url: z.string() });
export const endedSchema = z.object({ ended: z.number() });
export const auditSchema = z.object({
  events: z.array(
    z.object({
      id: z.number(),
      at: z.string(),
      actor_user_id: z.string().nullable(),
      actor: z.string(),
      action: z.string(),
      target_type: z.string().nullable(),
      target_id: z.string().nullable(),
      detail: z.record(z.string(), z.unknown()),
      ip: z.string().nullable(),
    }),
  ),
});
export type UserRow = z.infer<typeof userRowSchema>;
export type UserDetail = z.infer<typeof userDetailSchema>;
export type AuditEvent = z.infer<typeof auditSchema>["events"][number];
export type Role = (typeof ROLES)[number];
export type Status = (typeof STATUSES)[number];


// ---- portal: the signed-in user's own Kite connection --------------------------------------------------------------
export const kiteConnectionSchema = z.object({
  state: z.enum(["not_configured", "saved", "connected", "expired"]),
  api_key_hint: z.string().nullable(), // the last four characters only: the key, secret and token never reach the browser
  kite_user_id: z.string().nullable(),
  connected_at: z.string().nullable(),
  token_expires_at: z.string().nullable(),
  is_system: z.boolean(),
  redirect_url: z.string(), // the address to register as the redirect URL of the user's Kite Connect app
});
export const kiteLoginSchema = z.object({ login_url: z.string() });
export const kiteUserSchema = z.object({ kite_user: z.string() });
export const kiteSystemSchema = z.object({
  feed: z.object({ owner_id: z.string(), owner: z.string(), api_key_hint: z.string(), state: z.enum(["saved", "connected", "expired"]), token_expires_at: z.string().nullable() }).nullable(),
});
export type KiteConnection = z.infer<typeof kiteConnectionSchema>;


// ---- portal CRM and support tickets -------------------------------------------------------------------------------
export const noteListSchema = z.object({ notes: z.array(z.object({ id: z.string(), body: z.string(), created_at: z.string(), author: z.string() })) });
export const tagListSchema = z.object({ tags: z.array(z.object({ tag: z.string(), users: z.number() })) });
export const staffListSchema = z.object({ staff: z.array(z.object({ id: z.string(), name: z.string(), role: z.string() })) });
export const taskSchema = z.object({
  id: z.string(),
  title: z.string(),
  detail: z.string(),
  due_date: z.string().nullable(),
  status: z.enum(["OPEN", "DONE"]),
  created_at: z.string(),
  completed_at: z.string().nullable(),
  owner: z.string(),
  owner_id: z.string(),
  about: z.string().nullable(),
  about_id: z.string().nullable(),
});
export const taskListSchema = z.object({ tasks: z.array(taskSchema) });
export const TICKET_STATUSES = ["OPEN", "PENDING", "RESOLVED", "CLOSED"] as const;
export const PRIORITIES = ["LOW", "NORMAL", "HIGH"] as const;
export const ticketRowSchema = z.object({
  id: z.string(),
  number: z.number(),
  subject: z.string(),
  status: z.enum(TICKET_STATUSES),
  priority: z.enum(PRIORITIES),
  requester: z.string(),
  requester_id: z.string(),
  assignee: z.string().nullable(),
  assignee_id: z.string().nullable(),
  created_at: z.string(),
  updated_at: z.string(),
});
export const ticketListSchema = z.object({ total: z.number(), items: z.array(ticketRowSchema) });
export const ticketDetailSchema = ticketRowSchema.extend({
  messages: z.array(z.object({ id: z.string(), body: z.string(), internal: z.boolean(), created_at: z.string(), author: z.string(), mine: z.boolean() })),
});
export const ticketCreatedSchema = z.object({ number: z.number() });
export const idSchema = z.object({ id: z.string() });
export const tagSchema = z.object({ tag: z.string() });
export type Task = z.infer<typeof taskSchema>;
export type TicketRow = z.infer<typeof ticketRowSchema>;
export type TicketStatus = (typeof TICKET_STATUSES)[number];


// ---- portal dashboards ----------------------------------------------------------------------------------------------
const countsSchema = z.record(z.string(), z.number());
export const myDashboardSchema = z.object({
  kite: kiteConnectionSchema,
  tickets: z.object({ open: z.number(), latest: z.array(z.object({ ticket_id: z.string(), number: z.number(), subject: z.string(), status: z.string(), updated_at: z.string() })) }),
  tasks: z.object({ open: z.number(), overdue: z.number() }),
  security: z.object({ mfa_enabled: z.boolean(), last_login_at: z.string().nullable(), active_sessions: z.number() }),
});
export const opsDashboardSchema = z.object({
  users: z.object({ by_status: countsSchema, by_role: countsSchema }),
  signins: z.object({ successes_24h: z.number(), failures_24h: z.number() }),
  tickets: z.object({ open: z.number(), unassigned: z.number() }),
  tasks: z.object({ open: z.number(), overdue: z.number() }),
  kite: z.object({ connected: z.number(), feed: kiteSystemSchema.shape.feed }),
  feed: z.object({ state: z.enum(["STARTING", "CONNECTED", "RECONNECTING", "TOKEN_EXPIRED", "STOPPED"]), detail: z.string(), subscribed: z.number(), heartbeat_age: z.number(), tick_age: z.number().nullable() }).nullable(),
  recent: z.array(z.object({ id: z.number(), at: z.string(), actor: z.string(), action: z.string() })),
});
export type MyDashboard = z.infer<typeof myDashboardSchema>;
export type OpsDashboard = z.infer<typeof opsDashboardSchema>;


// ---- portal: the trading calendar (holidays and special sessions the live feed follows) ---------------------------------
export const marketCalendarSchema = z.object({
  today: z.object({ day: z.string(), windows: z.array(z.object({ start: z.string(), end: z.string() })) }),
  exceptions: z.array(z.object({ id: z.number(), day: z.string(), kind: z.enum(["SESSION", "CLOSED"]), start: z.string().nullable(), end: z.string().nullable(), note: z.string(), source: z.enum(["nse", "manual"]), needs_times: z.boolean() })),
});
export const marketIdSchema = z.object({ id: z.number() });
export type MarketCalendar = z.infer<typeof marketCalendarSchema>;


// ---- paper trading (UNVALIDATED research: nothing here places a real order) ----------------------------------------------
const decimal = z.string(); // money and quantities arrive as decimal strings and are only ever formatted, never computed
export const paperParamsSchema = z.object({ breakout: z.number(), trend_sma: z.number(), entry_rsi: z.number(), near_high: z.number(), cooldown: z.number(), max_positions: z.number() });
export const screenConfigSchema = z.object({
  screen: z.object({
    conditions: z.array(z.object({ field: z.string(), op: z.string(), value: z.unknown() })),
    match: z.string(),
    sort: z.string(),
    descending: z.boolean(),
  }),
  segments: z.array(z.string()),
});
export const paperAccountSchema = z.object({
  label: z.string(),
  options: z.object({
    universes: z.array(z.object({ key: z.string(), label: z.string() })),
    timeframes: z.array(z.object({ key: z.string(), label: z.string(), available: z.boolean() })),
    params: z.object({ trend_sma: z.array(z.number()), entry_rsi: z.array(z.number()), near_high: z.array(z.number()), cooldown: z.array(z.number()), max_positions: z.array(z.number()) }),
    ride_params: z.object({ breakout: z.array(z.number()), near_high: z.array(z.number()), cooldown: z.array(z.number()), max_positions: z.array(z.number()) }).optional(),
    breakout_params: z.object({ max_positions: z.array(z.number()) }).optional(), // the frozen breakout strategy has one setting: 10 or 20 slots
  }),
  account: z
    .object({
      strategy_id: z.string(),
      enabled: z.boolean(),
      mode: z.string(),
      initial_cash: decimal,
      started_on: z.string(),
      attention: z.string().nullable(),
      universe: z.string(),
      max_instruments: z.number().nullable(),
      timeframe: z.string(),
      params: paperParamsSchema.partial(), // a screener account only has max_positions
      screen: screenConfigSchema.nullable(), // the rules of a screener strategy, else null
      definition: z.string().nullable(), // the name of the strategy definition the account follows, else null
      config_id: z.string().nullish(), // the saved strategy this account runs (the Settings picker selects by it)
    })
    .nullable(),
});
export const paperDefinitionsSchema = z.object({
  label: z.string(),
  definitions: z.array(z.object({ experiment_id: z.number(), strategy_id: z.string(), version: z.number(), name: z.string(), state: z.enum(["awaiting_holdout", "failed_holdout", "ready"]), hidden: z.boolean() })),
});
export type PaperDefinitions = z.infer<typeof paperDefinitionsSchema>;
export const paperSummarySchema = z.object({
  equity: decimal,
  cash: decimal,
  invested: decimal,
  pnl: z.object({ realized: decimal, unrealized: decimal, fees: decimal, net: decimal }),
  positions: z.array(z.object({ instrument_id: z.number(), symbol: z.string(), qty: decimal, avg_cost: decimal, last_price: decimal, value: decimal, unrealized: decimal, upcoming: z.array(actionSchema) })),
  equity_curve: z.array(z.object({ day: z.string(), equity: decimal })),
  pending_orders: z.number(),
});
export const PAPER_STATUSES = ["PENDING", "APPROVED", "REJECTED", "EXPIRED", "FILLED", "FAILED"] as const;
export const paperOrderSchema = z.object({
  order_id: z.string(),
  instrument_id: z.number(),
  symbol: z.string(),
  side: z.enum(["BUY", "SELL"]),
  qty: decimal,
  ref_price: decimal,
  reason: z.string(),
  status: z.enum(PAPER_STATUSES),
  decision_day: z.string(),
  created_at: z.string(),
  expires_at: z.string(),
  fill_price: decimal.nullable(),
  fill_commission: decimal.nullable(),
  fill_day: z.string().nullable(),
  failure: z.string().nullable(),
  order_type: z.enum(["MARKET", "LIMIT"]),
  limit_price: decimal.nullable(),
  tick_size: decimal.nullable(), // the exchange price step of an open order's stock (a limit is rounded to it by the server)
  upcoming: z.array(actionSchema), // announced actions within days of an order that is still open
  strategy: z.string(), // the name of the strategy that proposed it (the account's saved strategy, its definition, or its kind)
});
export const marketZoneSchema = z.object({
  latest: z
    .object({
      day: z.string(),
      age_days: z.number(),
      live: z.boolean(), // true: worked out from live prices a moment ago; false: the nightly snapshot of the last close
      as_of: z.string().nullable(),
      fear_greed: z.number().nullable(),
      label: z.string().nullable(),
      trend: z.string().nullable(), // BULL | BEAR | SIDEWAYS | UNKNOWN
      volatility: z.string().nullable(), // CALM | NORMAL | STRESSED | UNKNOWN
      universe: z.number(),
      advancers: z.number(),
      decliners: z.number(),
      unchanged: z.number(),
      pct_above_50: z.number().nullable(),
      pct_above_200: z.number().nullable(),
      highs: z.number(),
      lows: z.number(),
    })
    .nullable(),
  drivers: z.array(z.object({ key: z.string(), name: z.string(), score: z.number(), reading: z.string().nullable().optional() })), // greediest first; reading is the figure behind the score, live only
  history: z.array(z.object({ day: z.string(), fear_greed: z.number().nullable(), trend: z.string().nullable() })), // oldest first
});
export type MarketZone = z.infer<typeof marketZoneSchema>;
export const zonePerformanceSchema = z.object({
  nifty: z.array(z.object({ day: z.string(), close: z.number() })), // Nifty 50 close for each day of the zone history, oldest first
  zones: z.array(
    z.object({
      zone: z.string(), // the four zones, then "All days"
      days: z.number(),
      forward: z.array(z.object({ horizon: z.number(), avg_pct: z.number().nullable(), up_pct: z.number().nullable(), excess_pct: z.number().nullable(), ci_pct: z.number().nullable(), episodes: z.number() })),
    }),
  ),
});
export type ZonePerformance = z.infer<typeof zonePerformanceSchema>;
export const sectorRotationSchema = z.object({
  as_of: z.string().nullable(),
  benchmark: z.string(),
  sectors: z.array(
    z.object({
      name: z.string(),
      symbol: z.string().nullable(), // the index symbol, for the members page
      now: z.object({ ltp: z.number(), prev_close: z.number(), change_pct: z.number(), as_of: z.string() }).nullable(), // live level and change today; none while the feed is off
      score: z.number(), // 0 to 100, ranked across the sectors
      close: z.number(),
      ret_1d: z.number().nullable(),
      ret_5d: z.number().nullable(),
      ret_21d: z.number().nullable(),
      ret_63d: z.number().nullable(),
      ret_252d: z.number().nullable(),
      above_50: z.boolean(),
      above_200: z.boolean(),
      rs_ratio: z.number(), // against its own 50-day norm: 100 is steady
      rs_momentum: z.number(),
      quadrant: z.string(), // Leading | Improving | Weakening | Lagging
    }),
  ),
});
export type SectorRotation = z.infer<typeof sectorRotationSchema>;
const evidenceSchema = z.object({ feature: z.string(), value: z.number(), effect: z.number() }); // effect in log-odds: above 0 pushed towards UP
export const forecastSchema = z.object({
  as_of: z.string().nullable(),
  product: z.string().optional(), // night | morning: which forecast this is
  cutoff: z.string().optional(), // when it was made and what it could see
  market: z.array(z.object({ horizon_days: z.number(), p_up: z.number(), evidence: z.array(evidenceSchema) })),
  sectors: z.array(z.object({ name: z.string(), p_1d: z.number().nullable(), p_5d: z.number().nullable(), evidence: z.array(evidenceSchema) })), // most bullish first
  record: z.array(
    z.object({
      subject: z.string(),
      product: z.string().optional(), // the record belongs to one product; night and morning are never mixed
      horizon_days: z.number(),
      live: z.boolean(), // false = walk-forward history
      n: z.number(),
      hit_rate: z.number(),
      base_rate: z.number(),
      base_hit: z.number(),
      brier_skill: z.number(),
      beats_guessing: z.boolean(),
      calibration: z.array(z.object({ predicted: z.number(), actual: z.number(), n: z.number() })),
    }),
  ),
  misses: z.array(z.object({ as_of: z.string(), p_up: z.number(), realized: z.number(), went_up: z.boolean(), evidence: z.array(evidenceSchema) })),
  labels: z.record(z.string(), z.string()).optional(),
  overnight: z
    .object({
      for_day: z.string(), // the session the forecast is for
      sp: z.number().nullable(), // % the US S&P 500, Nasdaq and the US VIX moved in the last session before it
      nq: z.number().nullable(),
      vix: z.number().nullable(),
      gift_gap_pct: z.number().nullable(), // what GIFT Nifty indicated at 08:45 IST against the last Nifty 50 close
      gift_history: z.array(z.object({ label: z.string(), days: z.number(), up_pct: z.number().nullable(), avg_pct: z.number().nullable() })),
    })
    .nullable()
    .optional(),
  today: z
    .object({ market_change_pct: z.number().nullable(), as_of: z.string().nullable(), sectors: z.record(z.string(), z.number()) }) // live change from yesterday's close; empty while the feed is off
    .nullable()
    .optional(),
});
export type Forecast = z.infer<typeof forecastSchema>;
export const rangeForecastSchema = z.object({
  latest: z
    .object({
      as_of: z.string(), // the session it was made after
      for_day: z.string(), // the session it forecasts
      made_at: z.string(),
      forecast_range: z.number(), // the expected high-low range of that session, % of its open
      actual_range: z.number().nullable(), // once it has traded
      version: z.string(),
    })
    .nullable(),
  five_session_avg: z.number().nullable(), // the simple baseline beside it, same unit
  yesterday_range: z.number().nullable(),
  record: z.array(z.object({ target_day: z.string(), forecast: z.number(), actual: z.number() })), // the latest resolved forecasts, newest first
  resolved: z.number(), // forecasts resolved so far
  needed: z.number(), // the resolved forecasts the one-time forward evaluation needs
});
export type RangeForecast = z.infer<typeof rangeForecastSchema>;
const industryMeasure = z.object({ median: z.number().nullable(), n: z.number() });
export const industriesSchema = z.object({
  as_of: z.string().nullable(),
  industries: z.array(z.object({
    name: z.string(),
    symbol: z.string().nullable(), // the sector index it stands for (opens its page); null for an NSE industry group
    stocks: z.number(),
    above_50: z.number().nullable(), // % of the group's stocks above their 50-day average
    above_200: z.number().nullable(),
    up_today: z.number().nullable(), // % of its stocks up on the day: live prices when they cover the group, else the previous session
    up_today_basis: z.enum(["live", "last close"]),
    median_1m: z.number().nullable(),
    avg_score: z.number().nullable(),
    scored: z.number(),
    top: z.array(z.string()), // best-scored names
    live_change: z.number().nullable(), // average change today of the group's stocks that have a live price
    live_up: z.number(),
    live_down: z.number(),
    fundamentals: z.object({
      pe: industryMeasure, roe: industryMeasure, profit_growth_ttm: industryMeasure, revenue_growth_ttm: industryMeasure,
      delivery_vs_avg: industryMeasure, fii_change: industryMeasure, dii_change: industryMeasure, promoter_change: industryMeasure,
      insider_buying: z.object({ stocks: z.number(), buys: z.number() }),
    }), // medians over the stocks that have the figure; null when fewer than 5 do
  })), // best average score first
});
export type Industries = z.infer<typeof industriesSchema>;
const rotationPeriod = z.object({ partial: z.boolean(), excess: z.number().nullable() }); // percentage points against the market's median stock
export const rotationSchema = z.object({
  as_of: z.string().nullable(),
  summary: z.string().nullable(),
  skipped: z.array(z.object({ name: z.string(), stocks: z.number() })),
  industries: z.array(z.object({
    name: z.string(),
    symbol: z.string().nullable(),
    stocks: z.number(),
    rank: z.number(),
    rank_before: z.number().nullable(), // rank 63 sessions ago
    rs: z.object({ m1: z.number().nullable(), m3: z.number().nullable(), m6: z.number().nullable(), m12: z.number().nullable() }),
    trend: z.number(),
    phase: z.enum(["Strong", "Fading", "Recovering", "Weak"]),
    above_200: z.number().nullable(),
    quarters: z.array(rotationPeriod.extend({ quarter: z.string() })),
    years: z.array(rotationPeriod.extend({ year: z.string() })),
    ahead_years: z.number(),
    counted_years: z.number(),
  })),
});
export type Rotation = z.infer<typeof rotationSchema>;
const nullNum = z.number().nullable();
export const sectorStocksSchema = z.object({
  symbol: z.string(),
  name: z.string(),
  as_of: z.string().nullable(),
  stocks: z.array(z.object({
    instrument_id: z.number(),
    symbol: z.string(),
    rank6: z.number().nullable(), // 1 = the sector's leader over 6 months
    rs: z.object({ m1: nullNum, m3: nullNum, m6: nullNum, m12: nullNum }), // points against the sector's median stock
    pe: nullNum, roe: nullNum, profit_growth: nullNum, revenue_growth: nullNum, delivery: nullNum, fii: nullNum, dii: nullNum, insider_buys: nullNum, score: nullNum,
  })),
});
export type SectorStocks = z.infer<typeof sectorStocksSchema>;
export const stockScoreSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  as_of: z.string().nullable(),
  scored: z.boolean(), // false: not liquid enough or too little data: no score rather than a guess
  score: z.number().nullable(),
  components: z.object({ trend: z.number().nullable(), participation: z.number().nullable(), smart_money: z.number().nullable(), quality: z.number().nullable() }),
  setup: z.string().nullable().optional(),
  why: z.string().nullable().optional(),
  history: z.array(z.object({ day: z.string(), score: z.number() })), // oldest first
});
export type StockScore = z.infer<typeof stockScoreSchema>;
/** The rise odds: a model's chance (and its rank among the stocks scored that day) of beating the median stock over the next 5 sessions. History is walk-forward, oldest first. */
/** Base patterns found on one stock's daily candles (src/algo/market/base_patterns.py): the buy-above (top of the range) and stop (low of the range) prices and what became of the order. */
export const basePatternsSchema = z.object({
  symbol: z.string(),
  patterns: z.array(z.object({ kind: z.enum(["tight", "cup", "pullback", "flag", "double_bottom", "asc_triangle", "sym_triangle", "inv_cup", "bear_flag", "double_top", "desc_triangle", "sym_triangle_dn"]), label: z.string(), bearish: z.boolean(), state: z.enum(["waiting", "breakout", "stopped", "failed", "expired", "done"]), start: z.string(), signal: z.string(), filled: z.string().nullable(), end: z.string(), trigger: z.number(), stop: z.number(), lines: z.array(z.array(z.object({ day: z.string(), price: z.number() }))) })),
});
export type BasePatterns = z.infer<typeof basePatternsSchema>;
const oddsPoint = z.object({ day: z.string(), prob: z.number(), pct: z.number() });
export const riseOddsSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  horizon: z.number(),
  kind: z.enum(["rel", "up"]),
  scored: z.boolean(),
  latest: oddsPoint.nullable(),
  history: z.array(oddsPoint),
  model_version: z.string().nullable(),
});
export type RiseOdds = z.infer<typeof riseOddsSchema>;
/** Where one stock stands today, described and never predicted (scripts/study_conditions.py: no direction edge survived testing). Every block is null when its data is missing. */
export const marketContextSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  as_of: z.string().nullable(),
  adjusted: z.boolean(), // a recent split or bonus: the stock's own numbers are withheld
  regime: z.object({ label: z.enum(["uptrend", "downtrend", "sideways"]), nifty_close: z.number(), as_of: z.string() }).nullable(),
  sector: z.object({ name: z.string(), n: z.number(), window: z.number(), sector_ret: z.number(), market_ret: z.number(), verdict: z.enum(["outperforming", "underperforming", "in line"]) }).nullable(),
  strength: z.object({ ret_60d: z.number().nullable(), nifty_ret_60d: z.number().nullable(), sector_ret_60d: z.number().nullable() }).nullable(),
  momentum: z.object({ rsi: z.number().nullable(), adx: z.number().nullable(), adx_label: z.string().nullable(), ema_trend: z.enum(["above", "below"]).nullable() }).nullable(),
  /** Facts about the latest completed daily candle against its own history (every reference excludes that candle); each field is null when its history is missing. Never what happens next. */
  breakout: z
    .object({
      above_20d_high: z.boolean().nullable(),
      high_20d: z.number().nullable(),
      breakout: z.enum(["crossed today", "already above", "none"]).nullable(),
      new_52w_high: z.boolean().nullable(),
      high_52w: z.number().nullable(),
      extension_atr: z.number().nullable(),
    })
    .nullable(),
});
export type MarketContext = z.infer<typeof marketContextSchema>;
export const riseOddsTopSchema = z.object({
  day: z.string().nullable(),
  horizon: z.number(),
  kind: z.enum(["rel", "up"]),
  side: z.enum(["top", "bottom"]),
  model_version: z.string().nullable(),
  items: z.array(z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), prob: z.number(), pct: z.number() })),
});
export type RiseOddsTop = z.infer<typeof riseOddsTopSchema>;
/** One past scored day's picks and the change of each since that day's close, session by session (null: not traded yet), with the median stock for comparison. */
const histPick = z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), prob: z.number(), price: z.number(), prices: z.array(z.number().nullable()), returns: z.array(z.number().nullable()) });
export const riseOddsHistorySchema = z.object({
  kind: z.enum(["rel", "up"]),
  day: z.string().nullable(),
  scored_days: z.array(z.string()),
  horizon: z.number(),
  sessions: z.array(z.string().nullable()),
  market_median_pct: z.array(z.number().nullable()),
  stocks: z.number(),
  top: z.array(histPick),
  bottom: z.array(histPick),
});
export type RiseOddsHistory = z.infer<typeof riseOddsHistorySchema>;
/** The newest rise odds (both kinds) of a list of stocks, keyed by instrument id; a stock never scored is absent. */
const latestPoint = z.object({ day: z.string(), prob: z.number(), pct: z.number() });
export const riseOddsLatestSchema = z.object({
  horizon: z.number(),
  items: z.record(z.string(), z.object({ up: latestPoint.optional(), rel: latestPoint.optional() })),
});
export type RiseOddsLatest = z.infer<typeof riseOddsLatestSchema>;
/** The hold signal (algo/market/hold_signal.py): a frozen buy / hold / sell rule. Each stock is ranked 0-100 each night; a flat stock at 90+ is bought at the next open, a held one at 20 or below is sold. */
const holdAction = z.enum(["BUY", "HOLD", "SELL", "NONE"]);
const holdPoint = z.object({ day: z.string(), action: holdAction, rank_pct: z.number(), prob: z.number(), in_position: z.boolean(), entry_day: z.string().nullable() });
const holdRule = z.object({ buy_at: z.number(), sell_at: z.number(), max_positions: z.number() });
export const holdSignalSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  scored: z.boolean(),
  latest: holdPoint.nullable(),
  model_version: z.string().nullable(),
  marks: z.array(z.object({ day: z.string(), action: z.enum(["BUY", "SELL"]), rank_pct: z.number() })),
  rule: holdRule,
});
export type HoldSignal = z.infer<typeof holdSignalSchema>;
/** The newest hold signal of a list of stocks, keyed by instrument id; a stock outside the scored universe is absent. */
export const holdSignalLatestSchema = z.object({ items: z.record(z.string(), holdPoint) });
export type HoldSignalLatest = z.infer<typeof holdSignalLatestSchema>;
const holdItem = z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), action: holdAction, rank_pct: z.number(), prob: z.number(), entry_day: z.string().nullable(), close: z.number().nullable() });
/** The day's recommendation from the rule: what to buy at the next open (best chance first), what to sell, what is held. */
export const holdSignalTodaySchema = z.object({
  day: z.string().nullable(),
  model_version: z.string().nullable(),
  scored: z.number(),
  buy_at: z.number(),
  sell_at: z.number(),
  max_positions: z.number(),
  counts: z.object({ buy: z.number(), sell: z.number(), hold: z.number(), in_position: z.number() }),
  buy: z.array(holdItem),
  sell: z.array(holdItem),
  holding: z.array(holdItem),
});
export type HoldSignalToday = z.infer<typeof holdSignalTodaySchema>;
/** The momentum x delivery signal (algo/market/momentum_signal.py): a frozen rule. Monthly, the best by rank(12-1 month return) + rank(60-session delivery %) fill 20 slots; a held stock is sold after its first close under its 100-session average. It did not replicate on the 2025-26 holdout. */
const momentumAction = z.enum(["BUY", "HOLD", "SELL"]);
export const momentumSignalSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  scored: z.boolean(),
  latest: z.object({ day: z.string(), action: momentumAction, in_position: z.boolean(), entry_day: z.string().nullable() }).nullable(),
  marks: z.array(z.object({ day: z.string(), action: z.enum(["BUY", "SELL"]), rank_pct: z.number().nullable() })),
  rule: z.object({ version: z.string(), slots: z.number(), delivery_floor: z.number(), dma: z.number() }),
});
export type MomentumSignal = z.infer<typeof momentumSignalSchema>;
/** The rise-odds basket (algo/market/rise_tilt.py, rule D): weekly, hold the stocks whose rise-odds rank is 95 or more and keep a held one while it stays at 80 or more. Development evidence only; it loses at double the trading cost. */
export const riseTiltSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  scored: z.boolean(),
  latest: z.object({ day: z.string(), action: momentumAction, in_position: z.boolean(), entry_day: z.string().nullable(), rank_pct: z.number().nullable() }).nullable(),
  marks: z.array(z.object({ day: z.string(), action: z.enum(["BUY", "SELL"]), rank_pct: z.number().nullable() })),
  rule: z.object({ version: z.string(), buy_at: z.number(), keep_at: z.number(), cadence: z.string() }),
});
export type RiseTilt = z.infer<typeof riseTiltSchema>;
/** The rank signal (algo/market/rank_signal.py): a frozen rule. Each night the liquid stocks are ranked 0-100 by their expected 20-session return against the others; the best not held are bought until 20 are held, a held one is sold on its second close in a row outside the top 25%. */
const rankAction = z.enum(["BUY", "HOLD", "WATCH", "SELL", "NONE"]);
const rankRule = z.object({ max_positions: z.number(), keep_top: z.number(), confirm: z.number(), horizon: z.number() });
const rankPoint = z.object({ day: z.string(), action: rankAction, rank_pct: z.number().nullable(), score: z.number().nullable(), in_position: z.boolean(), entry_day: z.string().nullable(), sell_signals: z.number() });
export const rankSignalSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  scored: z.boolean(),
  latest: rankPoint.nullable(),
  model_version: z.string().nullable(),
  marks: z.array(z.object({ day: z.string(), action: z.enum(["BUY", "SELL"]), rank_pct: z.number().nullable() })),
  rule: rankRule,
});
export type RankSignal = z.infer<typeof rankSignalSchema>;
const rankItem = z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), action: rankAction, rank_pct: z.number().nullable(), score: z.number().nullable(), entry_day: z.string().nullable(), sell_signals: z.number(), close: z.number().nullable() });
/** The day's calls of the rank rule: what to buy at the next open, what to sell (second sell signal in a row), what to watch (the first) and what it holds. */
export const rankSignalTodaySchema = z.object({
  day: z.string().nullable(),
  model_version: z.string().nullable(),
  scored: z.number(),
  rule: rankRule,
  counts: z.object({ buy: z.number(), sell: z.number(), watch: z.number(), hold: z.number(), in_position: z.number() }),
  buy: z.array(rankItem),
  sell: z.array(rankItem),
  watch: z.array(rankItem),
  holding: z.array(rankItem),
});
export type RankSignalToday = z.infer<typeof rankSignalTodaySchema>;
/** One stock's price over the 5 sessions after its high and low score days, per kind. A description of that stock, never a forecast. */
const effectStats = z.object({ n: z.number(), mean: z.number().nullable(), up_share: z.number().nullable() });
const effectKind = z.object({
  horizon: z.number(),
  enough: z.boolean(),
  days: z.number(),
  all: effectStats,
  bands: z.array(effectStats.extend({ band: z.string(), from: z.number(), to: z.number() })),
  rank_correlation: z.number().nullable(),
});
export const riseEffectSchema = z.object({ symbol: z.string(), name: z.string().nullable(), rel: effectKind, up: effectKind });
export type RiseEffect = z.infer<typeof riseEffectSchema>;
export const marketNewsSchema = z.object({
  items: z.array(z.object({ title: z.string(), url: z.string(), source: z.string(), published_at: z.string(), sentiment: z.number().nullable(), laya: z.number().nullable(), laya_confidence: z.number().nullable(), reading: z.enum(["positive", "negative", "mixed"]).nullable(), reading_value: z.number().nullable(), reading_model: z.enum(["laya", "words"]).nullable(), symbols: z.array(z.string()) })), // newest first; `reading` is the one to show: Laya's where it has scored the headline, else the word list's
  mood: z.array(z.object({ day: z.string(), avg: z.number(), n: z.number(), positive: z.number(), negative: z.number() })), // oldest first
  stocks: z.array(z.object({ symbol: z.string(), mentions: z.number(), avg: z.number() })),
});
export type MarketNews = z.infer<typeof marketNewsSchema>;
const stockLevelSchema = z.object({ price: z.number(), touches: z.number(), bars_since: z.number(), distance_pct: z.number() });
export const stockLevelsSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  as_of: z.string(),
  enough_history: z.boolean(),
  since_split: z.string().nullable().optional(),
  price: z.number().optional(),
  supports: z.array(stockLevelSchema).optional(), // below the price, nearest first
  resistances: z.array(stockLevelSchema).optional(), // above the price, nearest first
  status: z.object({ state: z.string(), level: z.number().nullable(), volume_ratio: z.number().nullable(), delivery_vs_avg: z.number().nullable() }).optional(),
  profile: z.object({ bins: z.array(z.object({ price: z.number(), share: z.number() })), poc: z.number(), value_low: z.number(), value_high: z.number() }).nullable().optional(),
  returns: z.object({ bins: z.array(z.object({ low: z.number(), high: z.number(), count: z.number() })), last: z.number(), last_percentile: z.number(), worst: z.number(), best: z.number() }).nullable().optional(),
  high_52w: z.number().optional(),
  low_52w: z.number().optional(),
  series: z.array(z.object({ day: z.string(), close: z.number() })).optional(),
});
export type StockLevels = z.infer<typeof stockLevelsSchema>;
export const riskCardSchema = z.object({
  symbol: z.string(),
  name: z.string().nullable(),
  as_of: z.string(),
  risk: z.number(),
  enough_history: z.boolean(),
  price: z.number().optional(),
  atr: z.number().optional(),
  atr_pct: z.number().optional(),
  stop_distance: z.number().optional(),
  stop_price: z.number().optional(),
  max_drawdown_pct: z.number().optional(),
  worst_day_pct: z.number().optional(),
  adv_value: z.number().optional(),
  qty: z.number().optional(),
  value: z.number().optional(),
  limited_by: z.string().optional(),
  cost_basis_value: z.number().optional(),
  round_trip_pct: z.number().nullable().optional(), // null: no cost schedule covers the day
  cost_vs_atr: z.number().nullable().optional(),
  cost_words: z.string().nullable().optional(),
});
export type RiskCard = z.infer<typeof riskCardSchema>;
export const liveStatusSchema = z.object({
  account: z.boolean(),
  open: z.boolean(), // the gate is open: live can run
  problems: z.array(z.string()),
  stage: z.string(),
  process: z.object({ state: z.string(), silent_s: z.number().nullable(), detail: z.string() }).nullable(),
});
export type LiveStatus = z.infer<typeof liveStatusSchema>;
export const paperOrdersSchema = z.object({ orders: z.array(paperOrderSchema) });
export const manualConditionSchema = z.object({ left: z.string(), op: z.enum(["<", "<=", ">", ">="]), right: z.string() });
export const manualTradeSchema = z.object({
  trade_id: z.string(),
  symbol: z.string(),
  instrument_id: z.number(),
  qty: decimal,
  conditions: z.array(manualConditionSchema),
  status: z.enum(["WAITING", "OPEN", "TRIGGERED", "CLOSED", "CANCELLED"]),
  entry_price: decimal.nullable(),
  trigger_detail: z.string().nullable(),
  exit_status: z.string().nullable(),
  created_at: z.string(),
  closed_at: z.string().nullable(),
});
export const manualTradesSchema = z.object({ trades: z.array(manualTradeSchema) });
export type ManualCondition = z.infer<typeof manualConditionSchema>;
export type ManualTrade = z.infer<typeof manualTradeSchema>;
export const priceAlertsSchema = z.object({
  alerts: z.array(z.object({
    alert_id: z.string(),
    instrument_id: z.number(),
    symbol: z.string(),
    conditions: z.array(manualConditionSchema),
    status: z.enum(["ACTIVE", "TRIGGERED"]),
    trigger_detail: z.string().nullable(),
    created_at: z.string(),
    triggered_at: z.string().nullable(),
  })),
});
export type PriceAlert = z.infer<typeof priceAlertsSchema>["alerts"][number];
export const paperRunsSchema = z.object({
  runs: z.array(z.object({ decision_day: z.string(), status: z.enum(["PROPOSED", "NO_CHANGE", "SKIPPED", "ERROR"]), reason: z.string().nullable(), orders: z.number(), universe: z.string().nullable(), strategy_version: z.string(), created_at: z.string() })),
});
export type PaperAccount = z.infer<typeof paperAccountSchema>;
export const portfolioRiskSchema = z.object({
  equity: z.string(),
  cash_pct: z.number().nullable(),
  top: z.object({ symbol: z.string(), pct: z.number() }).nullable(),
  effective_names: z.number().nullable(),
  sectors: z.array(z.object({ sector: z.string(), pct: z.number() })),
  missing_history: z.array(z.string()),
  volatility_pct: z.number().nullable(),
  beta: z.number().nullable(),
  avg_correlation: z.number().nullable(),
  days: z.number(),
  equity_drawdown_pct: z.number().nullable(),
});
export type PortfolioRisk = z.infer<typeof portfolioRiskSchema>;
/** The whole Kite account as one portfolio (shares bought by hand included): a state, and numbers only when Kite answered. */
export const kiteRiskSchema = portfolioRiskSchema.omit({ equity: true, equity_drawdown_pct: true }).partial().extend({
  state: z.enum(["ok", "not_connected", "expired", "unavailable"]),
  message: z.string().nullable(),
  equity: z.number().optional(),
  manual_value: z.number().optional(),
  manual_pct: z.number().nullable().optional(), // share of the account that was bought outside the platform
});
export type KiteRisk = z.infer<typeof kiteRiskSchema>;
export const journalSchema = z.object({
  declined: z.object({ rejected: z.number(), expired: z.number(), reasons: z.array(z.object({ reason: z.string(), count: z.number() })) }), // why orders were not taken
  summary: z.object({ trades: z.number(), wins: z.number(), win_rate_pct: z.number().nullable(), avg_return_pct: z.number().nullable(), avg_days: z.number().nullable(), net_pnl: z.string() }),
  trades: z.array(z.object({
    symbol: z.string(), instrument_id: z.number(), qty: z.string(), entry_day: z.string(), exit_day: z.string(), entry_price: z.string(), exit_price: z.string(),
    entry_reason: z.string(), exit_reason: z.string(), entry_odds_pct: z.number().nullable(), pnl: z.string(), return_pct: z.number(), days: z.number(),
  })),
});
export type Journal = z.infer<typeof journalSchema>;
export const scoreboardSchema = z.object({
  days: z.number(),
  trades: z.number(),
  win_rate_pct: z.number().nullable(),
  return_pct: z.number().nullable(),
  benchmark_pct: z.number().nullable(),
  excess_pct: z.number().nullable(),
  control: z.object({ median_pct: z.number(), p10_pct: z.number(), p90_pct: z.number(), beat_pct: z.number() }).nullable(),
  verdict: z.enum(["too_early", "ahead", "behind"]),
  note: z.string(),
  benchmark: z.string(),
  since: z.string(),
});
export type Scoreboard = z.infer<typeof scoreboardSchema>;
export const REJECT_REASONS = [
  ["too_big", "Too big"],
  ["weak_sector", "Weak sector"],
  ["bad_chart", "Don't like the chart"],
  ["too_costly", "Too costly"],
  ["already_exposed", "Already exposed"],
  ["changed_mind", "Changed my mind"],
  ["other", "Other"],
] as const;
const impactNum = z.number().nullable();
export const orderImpactSchema = z.object({
  value: z.number(),
  pct_of_equity: impactNum,
  stop_price: impactNum,
  risk_if_stopped: impactNum,
  risk_pct_of_equity: impactNum,
  atr_pct: impactNum,
  round_trip_pct: impactNum,
  cost_vs_atr: impactNum,
  share_of_adv_pct: impactNum,
  stock_pct_before: impactNum,
  stock_pct_after: impactNum,
  industry: z.string().nullable(),
  industry_pct_before: impactNum,
  industry_pct_after: impactNum,
  cash_pct_after: impactNum,
  warnings: z.array(z.string()),
  sectors: z.array(z.object({ name: z.string(), symbol: z.string().nullable(), phase: z.string(), rank: z.number(), of: z.number() })).optional(),
});
export type OrderImpact = z.infer<typeof orderImpactSchema>;
export const ticketSchema = z.object({ price: decimal, impact: orderImpactSchema, upcoming: z.array(actionSchema) });
export type Ticket = z.infer<typeof ticketSchema>;
export const ordersImpactSchema = z.object({ impacts: z.record(z.string(), orderImpactSchema) });
export type PaperSummary = z.infer<typeof paperSummarySchema>;
export type PaperOrder = z.infer<typeof paperOrderSchema>;
export type PaperRun = z.infer<typeof paperRunsSchema>["runs"][number];


// ---- trading costs: schedules per provider, with effective dates, sources and a calculator ---------------------------------
export const COST_STATUSES = ["verified", "extracted_unverified", "assumed_backfill"] as const;
export const costScheduleSchema = z.object({
  schedule_id: z.string(),
  version: z.string(),
  name: z.string(),
  broker: z.string(),
  product: z.enum(["DELIVERY", "INTRADAY"]),
  valid_from: z.string(),
  valid_until: z.string().nullable(),
  status: z.enum(COST_STATUSES),
  verified_by: z.string().nullable(),
  verified_at: z.string().nullable(),
  notes: z.string(),
  assumptions: z.array(z.string()),
  contract_note_min_brokerage: z.string().nullable(),
  components: z.array(z.object({ type: z.string(), side: z.enum(["BUY", "SELL", "BOTH"]), basis: z.string(), rate_pct: z.string().nullable(), amount: z.string().nullable(), minimum: z.string().nullable(), maximum: z.string().nullable(), source: z.string() })),
  sources: z.array(z.object({ key: z.string(), url: z.string(), retrieved_at: z.string(), quote: z.string(), locator: z.string() })),
});
export const costSchedulesSchema = z.object({ schedules: z.array(costScheduleSchema) });
export const costPreviewSchema = z.object({
  schedule: z.object({ id: z.string(), version: z.string(), status: z.enum(COST_STATUSES), valid_from: z.string(), valid_until: z.string().nullable() }),
  value: z.string(),
  lines: z.array(z.object({ type: z.string(), amount: z.string(), formula: z.string() })),
  total: z.string(),
});
export type CostSchedule = z.infer<typeof costScheduleSchema>;
export type CostPreview = z.infer<typeof costPreviewSchema>;

// ---- strategies: saved, named settings (UNVALIDATED research) -------------------------------------------------------------
export const strategyConfigSchema = z.object({
  config_id: z.string(),
  name: z.string(),
  strategy_id: z.string(),
  universe: z.string(),
  max_instruments: z.number().nullable(),
  timeframe: z.string(),
  params: paperParamsSchema.partial(), // a screener strategy only has max_positions
  screen: screenConfigSchema.nullable(), // the rules of a screener strategy, else null
  in_use: z.boolean(),
  created_at: z.string(),
  stage: z.enum(["RESEARCH", "PAPER", "LIVE"]),
  hidden: z.boolean().optional(), // hidden: out of the chart dropdown and the paper-trading picker, still saved
  definition: z.object({ strategy_id: z.string(), version: z.number(), sha256: z.string(), description: z.string() }).nullable().optional(), // a registered JSON strategy: its registry row
});
export const strategiesSchema = z.object({ label: z.string(), options: paperAccountSchema.shape.options, strategies: z.array(strategyConfigSchema) });
export const stageHistorySchema = z.object({
  label: z.string(),
  stage: z.enum(["RESEARCH", "PAPER", "LIVE"]),
  history: z.array(z.object({
    change_id: z.number(), from_stage: z.string(), to_stage: z.string(), approver: z.string(), at: z.string(),
    run_id: z.number().nullable(), reason: z.string(), waived: z.array(z.string()),
  })),
});
export type StageHistory = z.infer<typeof stageHistorySchema>;
export const strategyCreatedSchema = z.object({ config_id: z.string() });
export const strategyRegisteredSchema = z.object({ config_id: z.string(), strategy_id: z.string(), version: z.number() });
export type StrategyConfig = z.infer<typeof strategyConfigSchema>;
export type Strategies = z.infer<typeof strategiesSchema>;

// ---- strategy signals: one stock's buy/sell decisions (UNVALIDATED research, decisions only) ----------------------------------
export const signalDaySchema = z.object({
  day: z.string(),
  close: z.string(),
  sma: z.string().nullable(),
  rsi: z.string().nullable(),
  ready: z.boolean(),
  action: z.enum(["BUY", "SELL"]).nullable(),
  reason: z.string().nullable(),
  holding_after: z.boolean(),
  fill_day: z.string().nullable(),
  fill_price: z.string().nullable(),
  // the 100-share round trip this BUY or SELL belongs to (same on both ends); null on other days
  trade: z
    .object({
      qty: z.number(),
      status: z.enum(["closed", "open", "pending_entry", "pending_exit"]),
      entry_day: z.string().nullable(),
      entry_price: z.string().nullable(),
      exit_day: z.string().nullable(),
      exit_price: z.string().nullable(),
      mark_day: z.string().nullable(), // an open trade is marked at this day's close
      gross: z.string().nullable(),
      charges: z.string().nullable(),
      slippage: z.string().nullable(),
      cost: z.string().nullable(),
      net: z.string().nullable(),
      return_pct: z.string().nullable(),
    })
    .nullable()
    .optional(),
});
export const signalsSchema = z.object({
  label: z.string(),
  strategy: z.string(),
  params: paperParamsSchema.partial(),
  notes: z.array(z.string()),
  summary: z.object({ buys: z.number(), sells: z.number() }),
  days: z.array(signalDaySchema),
});
export type Signals = z.infer<typeof signalsSchema>;
export type SignalDay = z.infer<typeof signalDaySchema>;

// ---- live price of one stock: the feed's latest quote (decimal strings) ------------------------------------------------------
const depthLevels = z.array(z.object({ price: z.string(), qty: z.number(), orders: z.number() }));
export const liveSchema = z.object({
  today: z.string(), // the server's day in India
  // the candle still forming for the requested timeframe: `time` is a date (1d/1w/1mo) or UTC epoch seconds (intraday)
  candle: z.object({ time: z.union([z.number(), z.string()]), open: z.string(), high: z.string(), low: z.string(), close: z.string(), volume: z.string() }).nullable(),
  live: z.boolean(), // the feed is connected and has ticked within the last 30 seconds
  feed: z.object({ state: z.string().nullable(), last_tick_at: z.string().nullable() }),
  // market depth from the exchange's full packets: five best bids and offers (decimal strings), only while the feed is live
  depth: z
    .object({ buy: depthLevels, sell: depthLevels, total_buy: z.number(), total_sell: z.number() })
    .nullable(),
  session_date: z.string().nullable(), // the day (India) of the quote
  quote: z
    .object({ ltp: z.string(), open: z.string().nullable(), high: z.string().nullable(), low: z.string().nullable(), prev_close: z.string().nullable(), volume: z.string().nullable(), updated_at: z.string() })
    .nullable(),
});
export type Live = z.infer<typeof liveSchema>;

// ---- backtest studies: the owner's choices, locked at registration ------------------------------------------------------------
export const studyOptionsSchema = z.object({
  strategies: z.array(z.object({ id: z.string(), params: z.array(z.object({ name: z.string(), choices: z.array(z.number()).nullable(), default: z.number() })) })),
  segments: z.array(z.string()),
  timeframes: z.array(z.string()),
  brokers: z.array(z.object({ broker: z.string(), product: z.string() })),
  benchmarks: z.array(z.object({ name: z.string(), usable: z.boolean(), default: z.boolean() })),
  frozen_through: z.string().nullable(),
  survivorship_safe_from: z.string(),
  segment_lists_from: z.string(),
  max_trials: z.number(),
  holdout_share: z.array(z.number()),
  thresholds: z.record(z.string(), z.string()),
  families: z.array(z.object({ family_id: z.number(), name: z.string(), hypothesis: z.string(), studies: z.number(), trials: z.number() })),
});
export const familyCreatedSchema = z.object({ family_id: z.number() });
export const studySpecSchema = z.object({
  family_id: z.number().nullable().optional(),
  name: z.string(),
  hypothesis: z.string(),
  strategy_id: z.string(),
  grid: z.record(z.string(), z.array(z.number())),
  screen: z.object({ conditions: z.array(z.object({ field: z.string(), op: z.string(), value: z.unknown() })), match: z.enum(["all", "any"]), sort: z.string(), descending: z.boolean() }).nullable().optional(),
  universe: z.object({ segments: z.array(z.string()), before_segment_lists: z.string(), min_history_sessions: z.number() }),
  timeframe: z.string(),
  start: z.string(),
  end: z.string(),
  holdout_start: z.string(),
  capital: z.string(),
  capacity_multiple: z.string(),
  broker: z.string(),
  product: z.string(),
  slippage: z.object({ base_bps: z.string(), participation_bps_per_pct: z.string(), volatility_fraction: z.string() }),
  min_order_value: z.string(),
  max_order_value: z.string().nullable(),
  benchmark: z.string(),
  thresholds: z.record(z.string(), z.string()),
  accept_survivorship_bias: z.boolean(),
  filing_lag_days: z.number().optional(), // absent in studies registered before the field existed
});
export const studySchema = z.object({
  experiment_id: z.number(),
  name: z.string(),
  strategy_id: z.string(),
  hypothesis: z.string(),
  registered_at: z.string(),
  holdout_opened_at: z.string().nullable(),
  spec: studySpecSchema,
  combinations: z.array(z.record(z.string(), z.number())),
  data_freeze: z.object({ id: z.string(), through: z.string() }),
  cost_schedules: z.array(z.object({ schedule_id: z.string(), version: z.string(), broker: z.string(), product: z.string(), status: z.string(), valid_from: z.string(), valid_until: z.string().nullable() })),
  trials_planned: z.number(),
  trials_run: z.number(),
  sha256: z.string(),
  owner_user_id: z.string().nullable(),
});
export const studiesSchema = z.object({ studies: z.array(studySchema) });
export const studyCreatedSchema = z.object({ experiment_id: z.number() });
export type StudyOptions = z.infer<typeof studyOptionsSchema>;
export type StudySpec = z.infer<typeof studySpecSchema>;
export type Study = z.infer<typeof studySchema>;

export const studyRunSchema = z.object({
  run_id: z.number(),
  experiment_id: z.number(),
  kind: z.enum(["trials", "verdict", "holdout"]),
  status: z.enum(["QUEUED", "RUNNING", "DONE", "FAILED", "CANCELLED"]),
  total: z.number(),
  done: z.number(),
  current: z.string().nullable(),
  step_done: z.number(),
  step_total: z.number(),
  cancel_requested: z.boolean(),
  progress: z.object({ fraction: z.number(), elapsed_seconds: z.number(), eta_seconds: z.number().nullable(), step_done: z.number(), step_total: z.number() }).nullable(),
  error: z.string().nullable(),
  requested_by: z.string().nullable(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  finished_at: z.string().nullable(),
});
export const studyTrialSchema = z.object({
  trial_id: z.number(),
  params: z.record(z.string(), z.number()),
  status: z.enum(["DONE", "FAILED"]),
  metrics: z.record(z.string(), z.number().nullable()).nullable(),
  error: z.string().nullable(),
  seconds: z.number().nullable(),
  finished_at: z.string(),
  backtest_run: z.number().nullable(),
});
export const studyResultsSchema = z.object({
  run: studyRunSchema.nullable(),
  trials: z.array(studyTrialSchema),
  universe_coverage: z.array(z.object({ list: z.string(), from: z.string(), until: z.string(), in_segments: z.number(), matched: z.number(), usable: z.number() })),
});
export const studyRunCreatedSchema = z.object({ run_id: z.number() });
export type StudyRun = z.infer<typeof studyRunSchema>;
export type StudyTrial = z.infer<typeof studyTrialSchema>;
export type StudyResults = z.infer<typeof studyResultsSchema>;

const nstr = z.string().nullable();
export const backtestReportSchema = z.object({
  study: z.object({ experiment_id: z.number(), name: z.string() }).nullable(),
  run_id: z.number(),
  strategy_id: z.string(),
  strategy_version: z.string(),
  label: z.string().nullable(),
  params: z.record(z.string(), z.unknown()),
  start: z.string().nullable(),
  end: z.string().nullable(),
  created_at: z.string(),
  headline: z.object({ initial: z.string(), final: nstr, change: nstr, return: nstr, max_drawdown: z.string(), charges: z.string(), dividends: z.string() }),
  summary: z.object({
    trades: z.number(), wins: z.number(), losses: z.number(), win_rate: nstr, net_pnl: z.string(),
    gross_profit: z.string(), gross_loss: z.string(), profit_factor: nstr, avg_win: nstr, avg_loss: nstr,
    charges: z.string(), avg_holding_days: nstr, pre_charge_pnl: z.string(), cost_drag: nstr,
  }),
  curve: z.array(z.object({ date: z.string(), equity: z.string(), drawdown: z.string() })),
  round_trips: z.array(z.object({
    instrument_id: z.number(), symbol: z.string(), qty: z.string(), entry_day: z.string(), entry_price: z.string(),
    exit_day: z.string(), exit_price: z.string(), gross: z.string(), charges: z.string(), net: z.string(),
    holding_days: z.number(), return: nstr,
  })),
  benchmark: z
    .object({
      name: z.string(), note: nstr, curve: z.array(z.object({ date: z.string(), level: z.string() })),
      return: nstr, final: nstr, max_drawdown: nstr, sharpe: nstr,
      strategy_return: nstr, strategy_max_drawdown: nstr, strategy_sharpe: nstr,
    })
    .nullable(),
  monthly: z.array(z.object({ month: z.string(), net: z.string(), trades: z.number() })),
  by_weekday: z.array(z.object({ weekday: z.string(), trades: z.number(), net: z.string(), win_rate: nstr })),
  distribution: z.array(z.object({ label: z.string(), count: z.number() })),
  open_positions: z.array(z.object({ symbol: z.string(), instrument_id: z.number(), qty: z.string(), lots: z.number(), entry_day: z.string(), entry_price: z.string() })),
  by_stock: z.array(z.object({ symbol: z.string(), trades: z.number(), net: z.string(), win_rate: nstr, charges: z.string() })),
});
export type BacktestReport = z.infer<typeof backtestReportSchema>;

export const gateStatusSchema = z.enum(["PASS", "FAIL", "INSUFFICIENT_EVIDENCE", "NOT_APPLICABLE"]);
/** A check's result. `status` is absent on reports stored before the four-way verdicts: see gateState. */
export const gateSchema = z.object({ name: z.string(), passed: z.boolean(), detail: z.string(), status: gateStatusSchema.optional() });
export const studyHoldoutSchema = z.object({
  run_id: z.number(),
  passed: z.boolean(),
  created_at: z.string(),
  evidence: z.record(z.string(), z.number().nullable()),
  gates: z.array(gateSchema),
  refs: z.object({ chosen: z.record(z.string(), z.number()), benchmark: z.string(), benchmark_note: z.string().nullable(), window: z.array(z.string()), verdict_report: z.number() }),
});
export const studyVerdictSchema = z.object({
  holdout: studyHoldoutSchema.nullable(),
  holdout_run: studyRunSchema.nullable(),
  run: studyRunSchema.nullable(),
  report: z
    .object({
      report_id: z.number(),
      run_id: z.number(),
      passed: z.boolean(),
      thresholds_status: z.string(),
      n_trials: z.number(),
      created_at: z.string(),
      evidence: z.record(z.string(), z.number().nullable()),
      gates: z.array(gateSchema),
      refs: z.object({
        chosen: z.record(z.string(), z.number()),
        benchmark: z.string(),
        benchmark_note: z.string().nullable(),
        windows: z.array(z.object({
          train_from: z.string(), train_to: z.string(), test_from: z.string(), test_to: z.string(),
          chosen: z.record(z.string(), z.number()), sharpe: z.number().nullable(), return: z.number(),
        })),
        walk_forward: z.object({ train: z.number(), test: z.number(), embargo: z.number() }),
        cost_2x_run: z.number(),
        capital_run: z.number(),
        capital_multiple: z.string(),
      }),
    })
    .nullable(),
  trials_done: z.number(),
  trials_planned: z.number(),
});
export type StudyVerdict = z.infer<typeof studyVerdictSchema>;

// ---- screener (fundamental + technical) ----------------------------------------------------------------------------------
export const screenerMetaSchema = z.object({
  fields: z.array(z.object({ key: z.string(), label: z.string(), group: z.string(), kind: z.enum(["fundamental", "technical", "profile", "smart_money", "score"]), unit: z.string() })),
  presets: z.array(z.object({
    id: z.string(), name: z.string(), category: z.enum(["fundamental", "technical", "combined", "smart_money", "score"]), description: z.string(), sort: z.string(), descending: z.boolean(),
    conditions: z.array(z.object({ field: z.string(), op: z.string(), value: z.unknown() })),
  })),
});
export const screenerRunSchema = z.object({ total: z.number(), sort: z.string().nullable(), as_of: z.string().nullable().optional(), rows: z.array(z.record(z.string(), z.union([z.string(), z.number(), z.boolean(), z.null()]))) });
export type ScreenerMeta = z.infer<typeof screenerMetaSchema>;
export type ScreenerCondition = { field: string; op: string; value?: unknown };

export const actionWorklistSchema = z.object({
  total: z.number(),
  by_kind: z.record(z.string(), z.number()),
  items: z.array(
    z.object({
      symbol: z.string(),
      ex_date: z.string(),
      kind: z.string(),
      subject: z.string(),
      reason: z.string(),
      prev_close: z.string().nullable(),
      ex_close: z.string().nullable(),
      move_pct: z.string().nullable(),
      in_nifty200: z.boolean(),
      has_prices: z.boolean(),
      impact: z.number(),
    }),
  ),
});
export type ActionWorklist = z.infer<typeof actionWorklistSchema>;

const riskEvent = z.object({ ts: z.string(), scope: z.string().nullable(), mode: z.string(), by: z.string(), reason: z.string() });
const riskScope = z.object({ mode: z.string(), by: z.string(), reason: z.string(), ts: z.string() });
export const riskStateSchema = z.object({
  label: z.string(),
  account: z.object({ strategy_id: z.string() }).nullable(),
  switch: z.object({ effective: z.enum(["RUNNING", "PAUSE", "CANCEL", "FLATTEN"]), global: riskScope.nullable(), strategy: riskScope.nullable() }),
  events: z.array(riskEvent),
  limits: z.record(z.string(), z.unknown()).nullable(),
  limit_keys: z.array(z.object({ key: z.string(), kind: z.string(), help: z.string() })),
  can_global: z.boolean(),
});
export type RiskState = z.infer<typeof riskStateSchema>;
export type SwitchAction = "pause" | "cancel" | "resume" | "flatten";

const regulatoryItem = z.object({
  topic: z.string(),
  label: z.string(),
  help: z.string(),
  example: z.record(z.string(), z.unknown()),
  status: z.enum(["ok", "stale", "missing"]),
  value: z.unknown().nullable(),
  source: z.string().nullable(),
  effective_from: z.string().nullable(),
  last_verified: z.string().nullable(),
  verified_by: z.string().nullable(),
  expires_on: z.string().nullable(),
  days_since: z.number().nullable(),
});
export const regulatorySchema = z.object({
  today: z.string(),
  exchange: z.string(),
  segment: z.string(),
  max_age_days: z.number(),
  blocks_live: z.boolean(),
  problems: z.array(z.string()),
  items: z.array(regulatoryItem),
  can_edit: z.boolean(),
});
export type Regulatory = z.infer<typeof regulatorySchema>;
export type RegulatoryItem = z.infer<typeof regulatoryItem>;

// The signed-in person's own Kite account, read only. `platform_qty` is what the platform bought itself (its own filled orders);
// `outside_qty` is the rest, which the platform never sells.
export const brokerAccountSchema = z.object({
  state: z.enum(["ok", "not_connected", "expired", "unavailable"]),
  message: z.string().nullable(),
  read_at: z.string().nullable(),
  kite_user_id: z.string().nullable(),
  cash: decimal.nullable(),
  holdings: z.array(
    z.object({
      symbol: z.string(),
      instrument_id: z.number().nullable(), // our id, when we know the stock: opens its detail page
      quantity: decimal, // settled plus not yet settled
      unsettled: decimal,
      average_price: decimal,
      last_price: decimal,
      value: decimal,
      pnl: decimal,
      platform_qty: decimal,
      outside_qty: decimal,
    }),
  ),
  positions: z.array(z.object({ symbol: z.string(), instrument_id: z.number().nullable(), product: z.string(), quantity: decimal, average_price: decimal, last_price: decimal, pnl: decimal })),
  totals: z.object({ holdings_value: decimal, holdings_pnl: decimal }),
});
export type BrokerAccount = z.infer<typeof brokerAccountSchema>;


// ---- research intelligence (phases 1 to 5; read-only) ------------------------------------------------------------------
const intelCountsSchema = z.record(z.string(), z.number());
export const intelOverviewSchema = z.object({
  features: z.object({ by_status: intelCountsSchema }),
  alpha: z.object({ tests_ever_run: z.number(), by_status: intelCountsSchema }),
  factory: z.object({ definitions: z.number(), experiments: z.number(), trials: z.number() }),
  notes: z.object({ total: z.number() }),
  health: z.array(z.object({ scope: z.string(), status: z.enum(["PASS", "FAIL"]), detail: z.string(), at: z.string() })),
  allocation: z
    .object({ id: z.number(), method: z.string(), weights: z.record(z.string(), z.number()), cash: z.number(), notes: z.array(z.string()), by: z.string(), at: z.string() })
    .nullable(),
});
export const intelAlphaSchema = z.object({
  hypotheses: z.array(
    z.object({
      id: z.number(),
      batch: z.number(),
      feature: z.string(),
      version: z.string(),
      horizon: z.number(),
      status: z.enum(["CANDIDATE", "REJECTED"]),
      mean_ic: z.number().nullable(),
      icir: z.number().nullable(),
      p_adjusted: z.number().nullable(),
      direction: z.enum(["POSITIVE", "NEGATIVE"]).nullable(),
      sample_days: z.number().nullable(),
      at: z.string(),
    }),
  ),
});
export const intelNotesSchema = z.object({
  notes: z.array(z.object({ id: z.number(), kind: z.enum(["FINDING", "FAILURE", "DECISION", "LESSON"]), subject: z.string(), body: z.string(), tags: z.array(z.string()), by: z.string(), at: z.string() })),
});
export const intelDefinitionsSchema = z.object({
  definitions: z.array(
    z.object({
      strategy_id: z.string(), version: z.number(), description: z.string(), rebalance: z.string(), max_positions: z.number(), entry: z.string(), exit: z.string(),
      plain: z.object({ when: z.string(), summary: z.string(), buy: z.string(), sell: z.string(), size: z.string() }),
      hidden: z.boolean(), created_by: z.string(), created_at: z.string(), experiment_id: z.number().nullable(), study_name: z.string().nullable(), study: z.enum(["none", "registered", "running", "stopped", "done", "judged"]), trials_done: z.number(), verdict: z.boolean().nullable(), earlier_verdict: z.boolean().nullable(),
    }),
  ),
});
export const intelAllocationsSchema = z.object({
  allocations: z.array(
    z.object({ id: z.number(), method: z.string(), weights: z.record(z.string(), z.number()), cash: z.number(), notes: z.array(z.string()), risk_contribution: z.record(z.string(), z.number()), by: z.string(), at: z.string() }),
  ),
});
export type IntelOverview = z.infer<typeof intelOverviewSchema>;
export type IntelAlpha = z.infer<typeof intelAlphaSchema>;
export type IntelNotes = z.infer<typeof intelNotesSchema>;
export type IntelDefinitions = z.infer<typeof intelDefinitionsSchema>;
export type IntelAllocations = z.infer<typeof intelAllocationsSchema>;

export const intelProgressSchema = z.object({
  jobs: z.array(
    z.object({
      id: z.number(),
      job: z.string(),
      label: z.string(),
      status: z.enum(["RUNNING", "DONE", "FAILED"]),
      done: z.number(),
      total: z.number(),
      phase: z.string(),
      message: z.string(),
      started_at: z.string(),
      updated_at: z.string(),
      elapsed_s: z.number(),
      quiet_s: z.number().nullable(),
      alive: z.boolean().nullable(),
      stalled: z.boolean(),
      estimate: z.enum(["none", "uneven", "waiting", "overrun", "ok"]),
      per_step_s: z.number().nullable(),
      eta_s: z.number().nullable(),
    }),
  ),
});
export type IntelProgress = z.infer<typeof intelProgressSchema>;

export const intelFunnelSchema = z.object({
  stages: z.array(
    z.object({
      key: z.string(),
      title: z.string(),
      unit: z.string(),
      entered: z.number(),
      passed: z.number(),
      connected: z.boolean(),
      note: z.string(),
      dropped: z.array(z.object({ reason: z.string(), count: z.number() })),
    }),
  ),
});
export type IntelFunnel = z.infer<typeof intelFunnelSchema>;

const featureCheckSchema = z.object({ ok: z.boolean(), detail: z.string() });
export const intelFeaturesSchema = z.object({
  features: z.array(
    z.object({
      name: z.string(),
      version: z.string(),
      family: z.string(),
      measures: z.string(),
      unit: z.string(),
      inputs: z.array(z.string()),
      warmup: z.number(),
      status: z.enum(["NOT_REGISTERED", "DRAFT", "USABLE", "BLOCKED"]),
      status_reason: z.string().nullable(),
      validations: z.number(),
      validation: z
        .object({
          passed: z.boolean(),
          reasons: z.array(z.string()),
          at: z.string().nullable(),
          checks: z.object({ coverage: featureCheckSchema, reproducible: featureCheckSchema, stored_match: featureCheckSchema, no_lookahead: featureCheckSchema }),
        })
        .nullable(),
    }),
  ),
});
export type IntelFeatures = z.infer<typeof intelFeaturesSchema>;

export const holdoutSchema = z.object({
  budget: z.number(),
  consumed: z.number(),
  reserved: z.number(),
  left: z.number(),
  previously_tested: z.number(),
  audit_signed: z.boolean(),
  warnings: z.array(z.string()),
  batches: z.array(z.object({ batch_id: z.number(), state: z.string(), candidates: z.number(), frozen_at: z.string().nullable(), first_read: z.boolean(), members: z.array(z.string()) })),
  results: z.array(z.object({ name: z.string(), overall: z.enum(["PASS", "FAIL", "INCOMPLETE"]), checks: z.array(z.object({ gate: z.string(), verdict: z.string(), later: z.boolean() })) })),
  eligible: z.array(z.object({ candidate_id: z.string(), inner: z.object({ passed: z.boolean(), sharpe: z.number().nullable(), index_sharpe: z.number().nullable() }).nullable() })),
  cutoff: z
    .object({
      cutoff_id: z.number(),
      kind: z.string(),
      fired_at: z.string(),
      plan: z
        .object({ members: z.array(z.string()), carry_over: z.array(z.string()), excluded: z.record(z.string(), z.string()), problems: z.array(z.string()), can_freeze: z.boolean() })
        .nullable(),
    })
    .nullable(),
});
export type Holdout = z.infer<typeof holdoutSchema>;
export const holdoutFreezeSchema = z.object({ ok: z.boolean(), batch_id: z.number() });

// ---- NSE smart money: FII/DII flows, most active, delivery, deals, insider, one stock ------------------------------------
const n = z.number().nullable();
export const nseFlowsSchema = z.object({ rows: z.array(z.object({ date: z.string(), fii_buy: n, fii_sell: n, fii_net: n, dii_buy: n, dii_sell: n, dii_net: n })) });
export const nseActiveSchema = z.object({ day: z.string().nullable(), rows: z.array(z.object({ id: n, symbol: z.string(), close: z.number(), volume: z.number(), traded_value: z.number() })) });
export const nseDeliverySchema = z.object({ day: z.string().nullable(), rows: z.array(z.object({ id: n, symbol: z.string(), close: z.number(), volume: z.number(), delivery_qty: z.number(), delivery_pct: z.number() })) });
const dealRow = z.object({ date: z.string(), kind: z.string(), client: z.string(), side: z.string(), quantity: z.number(), price: z.number(), value_cr: z.number(), remarks: z.string().nullable() });
export const nseDealsSchema = z.object({ rows: z.array(dealRow.extend({ id: n, symbol: z.string() })) });
const insiderRow = z.object({ id: n.optional(), did: z.string(), symbol: z.string(), person: z.string(), category: z.string().nullable(), type: z.string().nullable(), mode: z.string().nullable(), quantity: n, value: n, pct_after: n, from_date: z.string().nullable(), intimation_date: z.string().nullable(), broadcast_at: z.string().nullable() });
export const nseInsiderSchema = z.object({ rows: z.array(insiderRow) });
export const nseInstrumentSchema = z.object({
  symbol: z.string(),
  delivery: z.array(z.object({ date: z.string(), close: z.number(), volume: z.number(), delivery_qty: z.number(), delivery_pct: n })),
  holdings: z.array(z.object({ period_end: z.string(), promoter: n, fii: n, dii: n, mf: n, insurance: n, retail: n, public: n, filed_at: z.string().nullable(), revised: z.boolean() })),
  insider: z.array(insiderRow),
  deals: z.array(dealRow),
});
export type NseFlows = z.infer<typeof nseFlowsSchema>;
export type NseInstrument = z.infer<typeof nseInstrumentSchema>;

// ---- Strategy pipeline: every strategy, how far it got and what it returned --------------------------------------------
const stageFigures = z.object({
  passed: z.boolean(),
  failed: z.array(z.string()),
  cagr: z.number().nullable(),
  total_return: z.number().nullable(),
  sharpe: z.number().nullable(),
  max_drawdown: z.number().nullable(),
  benchmark_sharpe: z.number().nullable(),
  window: z.array(z.string()).nullable(),
});
export const pipelineSchema = z.object({
  outer_visible: z.boolean(),
  code_dirty: z.boolean(),
  rows: z.array(
    z.object({
      experiment_id: z.number(),
      name: z.string(),
      family: z.string().nullable(),
      stage: z.enum(["development", "inner", "outer", "paper"]),
      outcome: z.enum(["ready", "stopped", "waiting", "running"]),
      why: z.string(),
      paper: z.string().nullable(),
      development: stageFigures.extend({ oos_sharpe: z.number().nullable() }).nullable(),
      inner: stageFigures.nullable(),
      outer: z.object({ overall: z.enum(["PASS", "FAIL", "INCOMPLETE"]), checks: z.array(z.object({ gate: z.string(), verdict: z.string(), later: z.boolean() })) }).nullable(),
    }),
  ),
});
export type Pipeline = z.infer<typeof pipelineSchema>;
export const pipelineUnrunSchema = z.object({ families: z.array(z.object({ family_id: z.number(), name: z.string(), studies: z.array(z.object({ experiment_id: z.number(), name: z.string(), strategy_id: z.string() })) })) });

export const watchlistSchema = z.object({ items: z.array(z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), added_at: z.string(), added_price: z.string().nullable() })) });
export type Watchlist = z.infer<typeof watchlistSchema>;

const quoteSchema = z.object({ ltp: z.string(), prev_close: z.string().nullable(), change: z.string().nullable(), change_pct: z.number().nullable(), source: z.enum(["live", "close"]), as_of: z.string() });
export const liveQuotesSchema = z.object({ quotes: z.record(z.string(), quoteSchema) });
export type LiveQuote = z.infer<typeof quoteSchema>;
export const liveIndicesSchema = z.object({
  live: z.boolean(),
  indices: z.array(z.object({ exchange: z.string(), symbol: z.string(), source: z.enum(["live", "daily"]), ltp: z.string(), prev_close: z.string().nullable(), change: z.string().nullable(), change_pct: z.number().nullable(), day_high: z.string().nullable(), day_low: z.string().nullable(), as_of: z.string(), spark: z.array(z.number()) })),
});
export type LiveIndices = z.infer<typeof liveIndicesSchema>;

export const indexMembersSchema = z.object({
  kind: z.enum(["index", "industry"]),
  symbol: z.string().nullable(),
  name: z.string(),
  as_of: z.string().nullable(), // the day NSE's list was stored; none for an industry group
  unmatched: z.number(), // listed stocks we have no instrument for
  members: z.array(z.object({ instrument_id: z.number(), symbol: z.string(), name: z.string().nullable(), industry: z.string() })),
});
export type IndexMembers = z.infer<typeof indexMembersSchema>;

export const stockNotesSchema = z.object({
  as_of: z.string(),
  notes: z.record(z.string(), z.array(z.object({ kind: z.string(), tone: z.enum(["good", "bad", "warn", "info"]), text: z.string(), rank: z.number(), detail: z.string().nullable() }))),
});
export type StockNote = z.infer<typeof stockNotesSchema>["notes"][string][number];

const nstrS = z.string().nullable();
const curveSchema = z.object({
  total_return_pct: nstrS, cagr_pct: nstrS, sharpe: nstrS, max_drawdown_pct: nstrS, calmar: nstrS,
  longest_underwater_sessions: z.number(), recovered: z.boolean(), exposure_pct: nstrS, trades_per_year: nstrS, cost_pct_of_capital: nstrS,
});
export const tradeSummarySchema = z.object({
  label: z.string(),
  qty: z.number(),
  buys: z.number(), sells: z.number(), closed: z.number(), open: z.number(), pending_entry: z.number(), unpriced: z.number(),
  wins: z.number(), losses: z.number(),
  gross: z.string(), cost: nstrS, net: nstrS, // cost and net are null when any trade has no cost schedule
  trades: z.array(z.object({
    status: z.enum(["closed", "open", "pending_entry", "pending_exit"]),
    entry_day: nstrS, entry_price: nstrS, exit_day: nstrS, exit_price: nstrS, mark_day: nstrS,
    gross: nstrS, cost: nstrS, net: nstrS, return_pct: nstrS,
    buy_day: nstrS, sell_day: nstrS, // the days the strategy called the BUY and the SELL (fills are the next sessions)
  })),
  // the strategy as a daily curve on this stock beside buy-and-hold; null when the range has under 2 sessions
  performance: z.object({
    capital: z.string(), sessions: z.number(), costs_included: z.boolean(),
    strategy: curveSchema, buy_hold: curveSchema,
    by_year: z.array(z.object({ year: z.number(), trades: z.number(), net: z.string(), return_pct: z.string(), buy_hold_return_pct: z.string() })),
    by_regime: z.array(z.object({ regime: z.string(), sessions: z.number(), days_held: z.number(), net: z.string(), buy_hold_net: z.string() })),
  }).nullable(),
});
export type TradeSummary = z.infer<typeof tradeSummarySchema>;

// AI review of one stock (the model's own call; its confidence is NOT a calibrated probability)
export const aiReviewSchema = z.object({
  review_id: z.string(), symbol: z.string(), as_of: z.string(), model: z.string(), prompt_version: z.string(),
  direction: z.enum(["up", "down", "sideways"]), confidence: z.number(), horizon_days: z.number(), summary: z.string(),
  reasons: z.array(z.string()), risks: z.array(z.string()), would_change_mind: z.array(z.string()), probs: z.object({ up: z.number(), sideways: z.number(), down: z.number() }).nullable(), created_at: z.string(), cached: z.boolean(),
});
export type AiReview = z.infer<typeof aiReviewSchema>;
export const aiRecordSchema = z.object({
  model: z.string(), reviews: z.number(), scored: z.number(), hits: z.number(), hit_rate_pct: z.number().nullable(),
  by_confidence: z.array(z.object({ label: z.string(), scored: z.number(), hits: z.number() })), unproven: z.boolean(), needed: z.number(),
});
export type AiRecord = z.infer<typeof aiRecordSchema>;
export const aiStateSchema = z.object({ enabled: z.boolean(), model: z.string().nullable(), review: aiReviewSchema.nullable(), record: aiRecordSchema.nullable() });
export type AiState = z.infer<typeof aiStateSchema>;
