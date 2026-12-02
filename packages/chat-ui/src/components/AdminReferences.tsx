/**
 * Status › Errors with a reference (suveryn-tracker#296; docs/design/admin.md, Status; board 83): the references of
 * the last 30 days, newest first, ten per page, each with when, the part in plain words and the reference itself,
 * and Copy, which puts the reference on the clipboard with its log line (lib/references.ts). Found by typing it, in
 * any case, with or without its dash. Nothing else about a failure is shown.
 */
import { CircleCheck } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { listReferences, type FailureReference } from "../api";
import { useT } from "../i18n";
import * as fmt from "../i18n/format";
import { dayLabel } from "../lib/conversations";
import { asWritten, clipboardText, found } from "../lib/references";
import { CopyButton, DataTable, NARROW, Pager, SearchField, useMedia, type TableColumn } from "../ui";

const PAGE = 10;

/** "today 10:21", "yesterday 16:05", "28 Nov 02:31": as the access log writes when. */
const when = (iso: string) => `${dayLabel(iso)} ${fmt.time(iso)}`;

export function AdminReferences({ reload }: { reload: number }) {
  const m = useT();
  const narrow = useMedia(NARROW);
  const [references, setReferences] = useState<FailureReference[] | null>(null);
  const [typed, setTyped] = useState("");
  const [page, setPage] = useState(0);
  useEffect(() => {
    listReferences().then((r) => setReferences(r.references)).catch(() => setReferences(null));
  }, [reload]);
  const shown = useMemo(() => found(references ?? [], typed), [references, typed]);
  useEffect(() => setPage(0), [typed]);
  if (references === null) return null; // not listed (no database yet): Status's checks say what is down

  const copy = (r: FailureReference) => (
    <CopyButton text={clipboardText(r, m)} label={m.copy} copiedLabel={m.copied} ariaLabel={m.referenceCopy({ ref: r.ref })} />
  );
  const columns: TableColumn<FailureReference & { id: string }>[] = [
    { id: "when", label: m.referencesColumns.when, render: (r) => when(r.at) },
    { id: "part", label: m.referencesColumns.part, render: (r) => m.referencePart[r.part] },
    { id: "ref", label: m.referencesColumns.reference, rowHeader: true,
      render: (r) => <span className="reference-row-ref"><span className="reference-ref">{r.ref}</span>{copy(r)}</span> },
  ];
  const rows = shown.slice(page * PAGE, page * PAGE + PAGE).map((r) => ({ ...r, id: r.ref }));
  const nothing = (
    <div className="reference-none-found">
      <p>{m.referenceNotFound({ ref: asWritten(typed) })}</p>
      <p className="caption">{m.referenceShape}</p>
    </div>
  );
  const pager = <Pager page={page} size={PAGE} total={shown.length} onPage={setPage}
                       text={{ range: (from, to, total) => m.pageRange({ from, to, total }), previous: m.previousPage, next: m.nextPage }} />;
  return (
    <section aria-labelledby="references" className="references">
      <h2 id="references" className="label">{m.references}</h2>
      {references.length === 0 ? (
        <p className="references-none"><CircleCheck size={16} aria-hidden className="ui-icon-ok" /> {m.referencesNone}</p>
      ) : (
        <>
          <div className="references-head" data-narrow={narrow || undefined}>
            <p className="caption">
              <span aria-live="polite">{typed ? m.referencesShown({ shown: shown.length, total: references.length })
                                              : m.referencesIntro({ n: references.length })}</span>{" "}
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
                      <span className="caption">{m.referencePart[r.part]} · {when(r.at)}</span>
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
