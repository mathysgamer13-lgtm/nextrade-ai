export type Market = "stock" | "etf" | "crypto" | "forex" | "commodity" | "index";
export type Regime = "bull" | "bear" | "range" | "stress";
export interface Check { name: string; ok: boolean; detail: string }
export interface Quote { price: number; currency: string; change: number | null; as_of: string; received_at: string; provider: string; realtime: boolean; age_seconds: number; status: "live" | "delayed" | "closed" | "stale" }
export interface Asset {
  symbol: string; name: string; market: Market; currency: string; exchange: string; provider: string; tradable: boolean; turnover_eur: number | null; source: string; favorite: boolean;
  quote: Quote | null; analysis: { score: number; verdict: Verdict; regime: Regime; best_strategy: string; bar_ts: string } | null;
}
export type Verdict = "buy" | "watch" | "avoid";
export interface Signal { strategy: string; name: string; invested: boolean; fresh: boolean; age: number; quality: number; trades: number; expectancy: number | null; version: number }
export interface Analysis {
  symbol: string; interval: string; price: number; regime: Regime; score: number; verdict: Verdict; best_strategy: string; bar_ts: string; created_at: string;
  indicators: Record<string, number | null> & { regime_changes?: unknown }; signals: Signal[]; components: { label: string; points: number; max: number; detail: string }[];
  ml: { status: string; prob?: number; base_rate?: number; version?: number; algo?: string };
}
export interface Trade {
  id: number; executed_at: string; symbol: string; name: string; market: Market; side: "buy" | "sell"; qty: number; ref_price: number; fill_price: number; currency: string; fx: number; notional_eur: number; fee_eur: number;
  slippage_eur: number; realized_pnl_eur: number | null; realized_pct: number | null; origin: Origin; managed_by: "manual" | "auto"; strategy: string; regime: string; score: number | null; reason: string; quote_provider: string; quote_as_of: string | null;
}
export type Origin = "manual" | "auto" | "stop_loss" | "take_profit";
export interface News { title: string; source: string; url: string; at: string; sentiment: number }
export interface AssetDetail extends Asset {
  news?: News[]; news_mood?: { score: number; count: number };
  full_analysis: Analysis | null; provider_error: string | null; fx: number | null; trades: Trade[];
  position: { qty: number; avg_price: number; managed_by: string; stop_loss: number | null; take_profit: number | null } | null;
}
export interface Position {
  symbol: string; name: string; market: Market; qty: number; avg_price: number; price: number; currency: string; value: number; cost: number; pnl: number; pnl_pct: number; weight: number;
  stop_loss: number | null; take_profit: number | null; managed_by: "manual" | "auto"; strategy: string; opened_at: string; protected_until: string; quote: Quote | null;
}
export interface Portfolio {
  equity: number; cash: number; exposure: number; unrealized: number; realized: number; fees: number; initial: number; total_return: number; day_return: number; day_change: number; drawdown: number; peak: number; since: string;
  stats: { closed: number; win_rate: number | null; profit_factor: number | null; realized_auto: number; realized_manual: number }; positions: Position[];
}
export interface Engine {
  state: "never" | "running" | "ok" | "stopped"; last_cycle_at: string | null; age_seconds: number | null; interval_seconds: number; ai_enabled: boolean; halted: boolean; halt_reason: string; halted_at: string | null;
  data_suspended: boolean; data_reason: string; analysed_hour?: number;
}
export interface Preferences { start_page: string; chart_type: "candles" | "line"; chart_interval: "15m" | "1h" | "4h" | "1d"; show_averages: boolean; hide_amounts: boolean; motion: boolean }
export interface PlanStatus { active: boolean; owner: boolean; plan: string; name: string; until: string | null; source: string; messages: number; backtest: boolean; capital: boolean; trial_used: boolean; stripe: boolean; payments: boolean }
export interface AuthState { plan: PlanStatus | null; needs_setup: boolean; authenticated: boolean; email: string | null; name: string | null; role: "owner" | "member" | null; google_enabled: boolean; google_linked: boolean; has_password: boolean; preferences: Preferences | null }
export type ActivityKind = "analysis" | "buy" | "sell" | "rejected" | "skipped" | "lesson" | "learning" | "params" | "incident" | "error" | "cycle" | "cycle_end";
export interface Act {
  id?: string; k?: number; kind: ActivityKind; at: string; title: string; detail: string; symbol: string;
  data: { score?: number; verdict?: Verdict; regime?: Regime; market?: Market; origin?: Origin; amount?: number; pnl?: number | null; pct?: number | null; won?: boolean; checks?: Check[]; passed?: number; analysed?: number; strategy?: string };
}
export interface RiskLimits { [k: string]: number }
export interface Fee { rate: number; minimum: number; slippage: number }
export interface AllSettings { risk: RiskLimits; fees: Record<string, Fee>; auto: { min_score: number; markets: Market[]; max_new_per_cycle: number }; notify: Record<string, boolean> }
export interface Candles { provider: string; interval: string; last_closed: string; rows: (number | null)[][] }
export interface Metrics {
  total_return: number; annual_return: number | null; max_drawdown: number; sharpe: number | null; volatility: number; exposure: number; fees: number; bars: number; from: string; to: string; trades: number; expectancy: number;
  t_stat: number; win_rate: number; profit_factor: number | null; open_trade: boolean;
}
export interface Point { t: number; v: number }
export interface LabResult {
  symbol: string; name: string; provider: string; interval: string; start: string; end: string; requested_start: string | null; fees: Fee;
  benchmark: { metrics: Metrics; equity: Point[] };
  results: { strategy: string; name: string; params: Record<string, number>; metrics: Metrics; equity: Point[]; warnings: string[];
    stability: { split: string; first: { trades: number; expectancy: number }; second: { trades: number; expectancy: number } };
    trades: { entry_at: string; exit_at: string; entry: number; exit: number; ret: number; reason: string; regime: string }[] }[];
}
export interface StrategyInfo {
  key: string; name: string; description: string; defaults: Record<string, number>; bounds: Record<string, [number, number]>; live: { trades: number; pnl: number; win_rate: number } | null;
  groups: { grp: string; name: string; version: number; params: Record<string, number>; activated_at: string | null; note: string; quality: number;
    stats: { regime: string; regime_name: string; trades: number; expectancy: number; t_stat: number; win_rate: number; profit_factor: number | null; max_drawdown: number | null; excess: number | null; excess_t: number | null; period_start: string | null; period_end: string | null }[] }[];
}
