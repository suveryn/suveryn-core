/**
 * Token usage views (suveryn-tracker#7, development context §5.3):
 * - UsageView: the signed-in user's own usage (never a colleague's);
 * - AdminUsage: Administration › Usage (components/Admin.tsx), administrators only: the office's usage
 *   in total and per user, with a notional cloud cost; its rates are changed in Administration › Settings.
 * Both pick a period (last hour, day, week, month, or whole local days) and show the totals and a
 * chart of input and output tokens (src/ui/charts.tsx, suveryn-tracker#46). Counts only: the server
 * never stores or returns text. Informational: nothing limits anyone.
 */
import { ArrowLeft, ChartColumn } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getMyUsage, getOfficeUsage, type OfficeUsageReport, type UsageReport, type UsageTotals } from "../api";
import { useT } from "../i18n";
import { amount, compact, date, list, time, whole } from "../i18n/format";
import type { AdminPage } from "./Admin";
import { bucketLabel, PRESETS, rangeFor, type Preset } from "../lib/usage";
import {
  ColumnChart, DateField, Segmented, TextButton,
  type ChartText, type Datum, type Series,
} from "../ui";
import { type Failure, FailureNotice, failureText } from "./FailureNotice";
import { worded } from "../lib/listed";

function useReport<R>(load: (start: Date, end?: Date) => Promise<R>) {
  const [preset, setPreset] = useState<Preset>("day");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [report, setReport] = useState<R | null>(null);
  const [error, setError] = useState<Failure>(null);
  const refresh = useCallback(async () => {
    const r = rangeFor(preset, new Date(), from, to);
    if (!r) return;
    try { setReport(await load(r.start, r.end)); setError(null); } catch (e) { setError(e); }
  }, [preset, from, to, load]);
  useEffect(() => { refresh(); }, [refresh]);
  return { preset, setPreset, from, setFrom, to, setTo, report, error, refresh };
}

function RangePicker({ preset, setPreset, from, setFrom, to, setTo }: {
  preset: Preset; setPreset: (p: Preset) => void; from: string; setFrom: (v: string) => void; to: string; setTo: (v: string) => void;
}) {
  const m = useT();
  const name: Record<Preset, string> = { hour: m.presetHour, day: m.presetDay, week: m.presetWeek, month: m.presetMonth, custom: m.presetCustom };
  return (
    <div className="range">
      <Segmented label={m.rangeLabel} value={preset} onChange={(p) => setPreset(p as Preset)}
                 options={PRESETS.map((p) => ({ value: p, label: name[p] }))} />
      {preset === "custom" && (
        <span className="range-dates">
          <DateField label={m.from} value={from} onChange={setFrom} size="small" className="range-date" />
          <DateField label={m.to} value={to} onChange={setTo} minValue={from || undefined} size="small" className="range-date" />
        </span>
      )}
    </div>
  );
}

function Totals({ totals, extra }: { totals: UsageTotals; extra?: { label: string; value: string } }) {
  const m = useT();
  // Tokens rounded ("3,9 M", "413 k"), as on board B07: the exact figures are in the table below.
  const cells = [[m.requests, whole(totals.requests)], [m.inputTokens, compact(totals.prompt_tokens)],
                 [m.outputTokens, compact(totals.completion_tokens)], [m.totalTokens, compact(totals.total_tokens)],
                 ...(extra ? [[extra.label, extra.value]] : [])];
  return (
    <dl className="totals">
      {cells.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
    </dl>
  );
}

/** A chart's words in the reader's language: its buttons, and what a screen reader says for a column. */
export function chartText(m: ReturnType<typeof useT>, category: string, locale?: string): ChartText {
  return {
    showTable: m.chartShowTable, showChart: m.chartShowChart, category, total: m.chartTotal,
    readOut: (column, values) => m.labelValue({ label: column, value: list(values.map((v) => m.chartValue(v)), locale) }),
  };
}

function useTokenSeries(): Series[] {
  const m = useT();
  return [{ id: "input", label: m.inputTokens }, { id: "output", label: m.outputTokens }];
}

/** Input and output tokens per step of the period. */
function Chart({ report }: { report: UsageReport }) {
  const m = useT();
  const text = chartText(m, m.chartTime);
  const series = useTokenSeries();
  const data: Datum[] = report.series.map((b) => ({
    key: b.start, label: bucketLabel(b.start, report.step), values: [b.prompt_tokens, b.completion_tokens],
  }));
  const { slots, every } = clock(report);
  // Within a day only the time, with the weekday on the first labels and where the day changes.
  const markLabel = report.step === "5 minutes" || report.step === "1 hour" ? (i: number, previous: number | null) => {
    const d = new Date(report.series[i].start);
    const sameDay = previous !== null && new Date(report.series[previous].start).toDateString() === d.toDateString();
    return sameDay ? time(d) : bucketLabel(report.series[i].start, report.step);
  } : undefined;
  return <ColumnChart label={m.chartLabel({ total: whole(report.totals.total_tokens), step: m.stepName({ step: report.step }) })} series={series}
                      data={data} format={whole} tick={compact} text={text} slots={slots} every={every} markLabel={markLabel} />;
}

/** Where each column sits on the clock, and the label intervals that read well for its step: every
 *  15 or 30 minutes, every 3 or 6 hours, on Mondays, … (the gateway's buckets start on whole steps). */
function clock(report: UsageReport): { slots: number[]; every: number[] } {
  const MONDAY = new Date(2000, 0, 3).getTime(); // as the gateway's buckets (usage.py ORIGIN)
  const DAY = 86_400_000;
  const at = (iso: string) => new Date(iso);
  const days = (d: Date) => Math.round((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime() - MONDAY) / DAY);
  const per: Record<UsageReport["step"], [(d: Date) => number, number[]]> = {
    "5 minutes": [(d) => d.getHours() * 12 + d.getMinutes() / 5, [1, 3, 6, 12, 24]],
    "1 hour": [(d) => d.getHours(), [1, 2, 3, 6, 12]],
    "1 day": [days, [1, 2, 7, 14]],
    "7 days": [(d) => days(d) / 7, [1, 2, 4, 13, 26]],
    "30 days": [(d) => d.getFullYear() * 12 + d.getMonth(), [1, 3, 6, 12]],
  };
  const [slot, every] = per[report.step];
  return { slots: report.series.map((b) => slot(at(b.start))), every };
}


/** A kind of usage in the reader's words (suveryn-tracker#159): one this version doesn't know gets neutral words. */
export function usageKindLabel(kind: string, m: ReturnType<typeof useT>): string {
  return worded(m.kind, kind, m.unknownValue);
}

function ByKind({ report }: { report: UsageReport }) {
  const m = useT();
  const kinds = Object.entries(report.by_kind);
  if (kinds.length < 2) return null;
  // One bar split by kind, with each kind's share under it (board B07).
  const total = kinds.reduce((sum, [, v]) => sum + v.total_tokens, 0) || 1;
  const pct = (n: number) => `${Math.round((n / total) * 100)} %`;
  return (
    <figure className="ui-chart kind-bar" aria-label={m.kindsLabel}>
      <div className="kind-bar-track" aria-hidden>
        {kinds.map(([k, v], i) => <span key={k} data-series={i % 4} style={{ flexGrow: v.total_tokens }} />)}
      </div>
      <figcaption className="kind-bar-legend">
        {kinds.map(([k, v], i) => (
          <span key={k}><span className="kind-bar-swatch" data-series={i % 4} aria-hidden />{usageKindLabel(k, m)} <b>{pct(v.total_tokens)}</b></span>
        ))}
      </figcaption>
    </figure>
  );
}

/** What stands after a person's name in the table per user, by user id: nothing for most. Only where two rows would
 *  read the same does each get its username (or, having none, the first eight characters of its id), and a user the
 *  office no longer knows gets those eight characters: enough to tell rows apart, never more (board 85,
 *  suveryn-tracker#313; it was a tooltip). */
export function afterName(rows: { user_id: string; name?: string | null; username?: string | null }[], unknown: string): Record<string, string> {
  const shown = (u: (typeof rows)[number]) => u.name ?? u.username ?? unknown;
  const times = new Map<string, number>();
  for (const u of rows) times.set(shown(u), (times.get(shown(u)) ?? 0) + 1);
  const more: Record<string, string> = {};
  for (const u of rows) {
    const id = u.user_id.slice(0, 8);
    if (!u.name && !u.username) more[u.user_id] = id;
    else if ((times.get(shown(u)) ?? 0) > 1) more[u.user_id] = u.name && u.username ? u.username : id;
  }
  return more;
}

export function ViewHeader({ icon, title, onBack }: { icon: React.ReactNode; title: string; onBack: () => void }) {
  const m = useT();
  return (
    <header className="view-head">
      <TextButton onPress={onBack}><ArrowLeft size={14} aria-hidden /> {m.backToChat}</TextButton>
      <h1>{icon} {title}</h1>
    </header>
  );
}

/** The signed-in user's own usage. */
/** "1 October 2024": where the raw usage kept begins (the retention, 24 months). */
const keptFrom = (iso: string) => date(iso);

export function UsageView({ onBack }: { onBack: () => void }) {
  const m = useT();
  const r = useReport(getMyUsage);
  return (
    <section className="view">
      <ViewHeader icon={<ChartColumn size={18} aria-hidden />} title={m.yourUsage} onBack={onBack} />
      <p className="view-intro">{m.usageIntro}</p>
      <RangePicker {...r} />
      {r.error != null && <FailureNotice failure={r.error} onRetry={r.refresh}>{m.usageUnavailable({ why: failureText(r.error) })}</FailureNotice>}
      {r.report && (r.report.totals.requests === 0 ? <p className="caption">{m.noUsage}</p> : (
        <>
          <Totals totals={r.report.totals} />
          {r.report.totals_only_before && <p className="caption">{m.ownUsageKeptFrom({ date: keptFrom(r.report.totals_only_before) })}</p>}
          <Chart report={r.report} />
          <ByKind report={r.report} />
        </>
      ))}
    </section>
  );
}

/** Administrators: the office's usage, per user, with the notional cloud cost and its rates. */
/** Administration › Usage: the office's usage in total and per user, with the notional cost and its rates. */
export function AdminUsage({ onOpen }: { onOpen: (page: AdminPage) => void }) {
  const m = useT();
  const r = useReport(getOfficeUsage);
  const report = r.report as OfficeUsageReport | null;
  const more = report ? afterName(report.per_user, m.unknownUser) : {};
  return (
    <>
      <RangePicker {...r} />
      {r.error != null && <FailureNotice failure={r.error} onRetry={r.refresh}>{m.usageUnavailable({ why: failureText(r.error) })}</FailureNotice>}
      {report && (
        <>
          <h2 className="label">{m.officeUsage}</h2>
          <Totals totals={report.totals} extra={{ label: m.costTile, value: amount(report.cost, report.rates.currency) }} />
          <p className="caption">{m.costExplain}</p>
          {report.totals.requests === 0 ? <p className="caption">{m.noUsage}</p> : (
            <>
              <Chart report={report} />
              <h2 className="label">{m.kindsLabel}</h2>
              <ByKind report={report} />
              <h2 className="label">{m.perUser}</h2>
              {report.totals_only_before && <p className="caption">{m.perUserKeptFrom({ date: keptFrom(report.totals_only_before) })}</p>}
              <div className="table-wrap">
                <table className="usage-table">
                  <thead><tr><th scope="col">{m.user}</th><th scope="col">{m.requests}</th><th scope="col">{m.inputTokens}</th>
                    <th scope="col">{m.outputTokens}</th><th scope="col">{m.totalTokens}</th><th scope="col">{m.notionalCost}</th></tr></thead>
                  <tbody>
                    {report.per_user.map((u) => (
                      <tr key={u.user_id}>
                        <th scope="row">{u.name ?? u.username ?? m.unknownUser}{more[u.user_id] && <span className="usage-who-more"> · {more[u.user_id]}</span>}</th>
                        <td>{whole(u.totals.requests)}</td><td>{whole(u.totals.prompt_tokens)}</td>
                        <td>{whole(u.totals.completion_tokens)}</td><td>{whole(u.totals.total_tokens)}</td>
                        <td>{u.cost !== null ? amount(u.cost, report.rates.currency) : ""}</td>
                      </tr>
                    ))}
                  </tbody>
                  {report.per_user.length > 1 && (
                    <tfoot className="ui-foot"><tr>
                      <th scope="row" className="ui-total">{m.chartTotal}</th>
                      <td className="ui-total">{whole(report.totals.requests)}</td><td className="ui-total">{whole(report.totals.prompt_tokens)}</td>
                      <td className="ui-total">{whole(report.totals.completion_tokens)}</td><td className="ui-total">{whole(report.totals.total_tokens)}</td>
                      <td className="ui-total">{amount(report.cost, report.rates.currency)}</td>
                    </tr></tfoot>
                  )}
                </table>
              </div>
            </>
          )}
          <p className="caption">
            {m.rateInput}: {amount(report.rates.input_per_million, report.rates.currency)} · {m.rateOutput}:{" "}
            {amount(report.rates.output_per_million, report.rates.currency)}.{" "}
            <TextButton link onPress={() => onOpen("settings")}>{m.changeInSettings}</TextButton>
          </p>
        </>
      )}
    </>
  );
}

