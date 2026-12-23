/**
 * Status › Errors with a reference (suveryn-tracker#296; docs/design/admin.md, Status; board 83): the references of
 * the last 30 days, newest first, ten per page, each with when, the part in plain words and the reference itself,
 * and Copy, which puts the reference on the clipboard with its log line (lib/references.ts), its time in the
 * appliance's time zone. Found by typing it, in any case, with or without its dash; a whole reference that isn't
 * among those listed (the server lists the newest 500) is asked of the server. Nothing else about a failure is shown.
 */
import { CircleAlert, CloudOff, CircleCheck } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { listReferences, type FailureReference } from "../api";
import { useT } from "../i18n";
import * as fmt from "../i18n/format";
import { dayLabel } from "../lib/conversations";
import { asWritten, clipboardText, found, toAsk } from "../lib/references";
import { CopyButton, DataTable, InlineNotice, NARROW, Pager, SearchField, useMedia, type TableColumn } from "../ui";
import { worded } from "../lib/listed";
import { limits } from "../generated/limits";

const PAGE = limits.screen.references_page_rows;

/** "Today 10:21", "Yesterday 16:05", "28 Nov 02:31": as the access log writes when. */
const when = (iso: string) => `${dayLabel(iso)} ${fmt.time(iso)}`;

type Listed = { references: FailureReference[]; zone: string };

export function AdminReferences({ reload }: { reload: number }) {
  const m = useT();
  const narrow = useMedia(NARROW);
  const [listed, setListed] = useState<Listed | null>(null);
  const [failed, setFailed] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);
  const [typed, setTyped] = useState("");
  const [asked, setAsked] = useState<FailureReference[]>([]);  // found by the server beyond the newest listed
  const askedFor = useRef(new Set<string>());                     // each asked once per visit (lib/references.ts, toAsk)
  const [page, setPage] = useState(0);
  useEffect(() => {
    listReferences()
      .then((r) => { setListed({ references: r.references, zone: r.time_zone }); setFailed(false); })
      .catch(() => setFailed(true));  // what was listed stays; the line says it can't be read now
  }, [reload]);
  const all = useMemo(() => {
    const known = new Set((listed?.references ?? []).map((r) => r.ref));
    return [...(listed?.references ?? []), ...asked.filter((r) => !known.has(r.ref))];
  }, [listed, asked]);
  const shown = useMemo(() => found(all, typed), [all, typed]);
  useEffect(() => setPage(0), [typed]);
  // a whole reference not among those listed: the server keeps more than it lists (references.MAX_LISTED)
  useEffect(() => {
    const q = listed && toAsk(typed, listed.references, askedFor.current);
    if (!q) return;
    askedFor.current.add(q);
    listReferences(q).then((r) => { if (r.references.length) setAsked((before) => [...before, ...r.references]); })
      .catch(() => { askedFor.current.delete(q); setFailed(true); });  // not answered: asked again when typed again
  }, [typed, listed]);

  const heading = <h2 id="references" className="label">{m.references}</h2>;
  if (!listed) {
    return failed ? (
      <section aria-labelledby="references" className="references">
        {heading}
        <InlineNotice status icon={<CloudOff size={14} />}>{m.referencesUnavailable} {m.tryingInAMinute}</InlineNotice>
      </section>
    ) : null;  // still being read
  }
  const total = listed.references.length;
  const copy = (r: FailureReference) => (
    <CopyButton text={clipboardText(r, m, listed.zone)} label={m.copy} copiedLabel={m.copied}
                ariaLabel={m.referenceCopy({ ref: r.ref })} onFail={() => setCopyFailed(true)} />
  );
  const columns: TableColumn<FailureReference & { id: string }>[] = [
    { id: "when", label: m.referencesColumns.when, render: (r) => when(r.at) },
    { id: "part", label: m.referencesColumns.part, render: (r) => worded(m.referencePart, r.part, m.unknownValue) },
    { id: "ref", label: m.referencesColumns.reference, rowHeader: true, render: (r) => <span className="reference-ref">{r.ref}</span> },
    { id: "copy", label: m.copy, hideLabel: true, render: copy },
  ];
  const rows = shown.slice(page * PAGE, page * PAGE + PAGE).map((r) => ({ ...r, id: r.ref }));
  const nothing = (
    <div className="reference-none-found">
      {/* announced: the count line above doesn't change when nothing is found */}
      <p role="status">{m.referenceNotFound({ ref: asWritten(typed) })}</p>
      <p className="caption">{m.referenceShape}</p>
    </div>
  );
  const pager = <Pager page={page} size={PAGE} total={shown.length} onPage={setPage}
                       text={{ range: (from, to, total) => m.pageRange({ from, to, total }), previous: m.previousPage, next: m.nextPage }} />;
  return (
    <section aria-labelledby="references" className="references">
      {heading}
      {failed && <InlineNotice status icon={<CloudOff size={14} />}>{m.referencesUnavailable} {m.tryingInAMinute}</InlineNotice>}
      {copyFailed && <InlineNotice tone="error" alert icon={<CircleAlert size={14} />}>{m.copyFailed}</InlineNotice>}
      {total === 0 && asked.length === 0 ? (
        <p className="references-none"><CircleCheck size={16} aria-hidden className="ui-icon-ok" /> {m.referencesNone}</p>
      ) : (
        <>
          <div className="references-head" data-narrow={narrow || undefined}>
            <p className="caption">
              <span aria-live="polite">{referencesLine(typed.length > 0, shown.length, total, m)}</span>{" "}
              {m.referencesExplained}
            </p>
            <SearchField label={m.referenceSearch} value={typed} onChange={setTyped} className="references-search" />
          </div>
          {narrow ? (
            <>
              {shown.length === 0 ? nothing : (
                <ul className="references-blocks">
                  {rows.map((r) => (
                    <li key={r.ref}>
                      <span className="reference-row-ref"><span className="reference-ref">{r.ref}</span>{copy(r)}</span>
                      <span className="caption">{worded(m.referencePart, r.part, m.unknownValue)} · {when(r.at)}</span>
                    </li>
                  ))}
                </ul>
              )}
              {pager}
              <p className="caption">{m.referencesOlder}</p>
            </>
          ) : (
            <DataTable label={m.references} columns={columns} rows={rows} empty={nothing} className="references-table"
                       footer={<span className="overview-foot-end"><span>{m.referencesOlder}</span>{pager}</span>} />
          )}
        </>
      )}
    </section>
  );
}

/** The count line over the list: how many of the list the search shows, or how many there are. With nothing found
 *  it stays the list's count, and the table says which reference isn't in it: "none" isn't said twice
 *  (suveryn-tracker#311). */
export function referencesLine(searching: boolean, shown: number, total: number, m: ReturnType<typeof useT>): string {
  return searching && shown > 0 ? m.referencesShown({ shown, total }) : m.referencesIntro({ n: total });
}
