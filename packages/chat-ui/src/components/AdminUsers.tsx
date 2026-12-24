/**
 * Administration › Users (docs/design/admin.md, artboards 32, 34 and 39): the office's accounts, managed here
 * so nobody needs Keycloak's console. The list (name and e-mail, administrator, last sign-in, on or off), *Add
 * user* (the page's one orange button), a row menu per account, and *Sign-ins and changes*.
 *
 * The appliance sends no e-mail, so adding someone or resetting a password shows a temporary password once, to
 * pass on; it works until its first use, when Keycloak asks for the person's own (no expiry kept beside Keycloak). Switching off someone who manages cases hands each case over inside the dialog first. There is
 * always one administrator: the menu item is disabled with the reason under it, and the gateway refuses too.
 */
import {
  Copy, Ellipsis, ExternalLink, Folder, LogOut, Printer, RectangleEllipsis, RefreshCw, Shield, ShieldOff, Smartphone,
  Trash, TriangleAlert, UserPlus, UserRoundCheck, UserRoundX
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  accountDeletion, addAccount, deleteAccount, handOver, listAccountEvents, listAccounts, listAdminCases, resetAccountPassword, resetAccountTwoStep,
  setAccountAdmin, setAccountEnabled, signAccountOut,
  type Account, type AccountDeletion, type AccountEvent, type AdminCase, type TemporaryPassword, type UsersList,
} from "../api";
import { useT } from "../i18n";
import { time } from "../i18n/format";
import { dayLabel } from "../lib/conversations";
import { LinkButton, ActionMenu, Avatar, Button, Checkbox, DataTable, Dialog, FilterSelect, Form, NARROW, Notice, SearchField, SelectField, TextButton, TextField, useMedia, type MenuEntry, type TableColumn } from "../ui";
import { type Failure, canRetry, dialogFailure, failureIcon, failureText, failureTextBesideRetry } from "./FailureNotice";
import { messageText } from "../lib/messages";
import { worded } from "../lib/listed";
import { limits } from "../generated/limits";

type Filter = "on" | "off" | "all";
type Confirm = { kind: "admin_on" | "admin_off" | "password" | "two_step" | "sign_out" | "off" | "on" | "delete"; user: Account };

const timeLabel = (iso: string) => time(iso);
const whenLabel = (iso: string) => `${dayLabel(iso)} ${timeLabel(iso)}`;

export function AdminUsers({ me, consoleUrl, onLostAdministration }: { me: string; consoleUrl: string | null; onLostAdministration: () => void }) {
  const m = useT();
  const narrow = useMedia(NARROW);
  const [list, setList] = useState<UsersList | null>(null);
  const [failed, setFailed] = useState<Failure>(null);
  const [q, setQ] = useState("");
  const [filter, setFilter] = useState<Filter>("on");
  const [adding, setAdding] = useState(false);
  const [temporary, setTemporary] = useState<TemporaryPassword | null>(null);
  const [confirm, setConfirm] = useState<Confirm | null>(null);
  const [events, setEvents] = useState<AccountEvent[] | null>(null);
  const [allEvents, setAllEvents] = useState(false);

  const load = useCallback(async () => {
    try {
      setList(await listAccounts());
      setFailed(null);
    } catch (e) {
      setFailed(e);
    }
  }, []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { listAccountEvents(allEvents ? 200 : 20).then(setEvents).catch(() => setEvents(null)); }, [allEvents, list]);

  const users = list?.users ?? [];
  const counted = users.filter((u) => u.enabled).length;
  const admins = users.filter((u) => u.admin && u.enabled);
  const over = list?.agreement_users != null && counted > list.agreement_users;
  const query = q.trim().toLowerCase();
  const shown = users.filter((u) => (filter === "all" || (filter === "on") === u.enabled)
    && (!query || u.name.toLowerCase().includes(query) || u.email.toLowerCase().includes(query)));

  const menu = (u: Account): MenuEntry[] => {
    const self = u.sub === me;
    const lastAdmin = u.admin && admins.length === 1 && admins[0].sub === u.sub;
    return [
      u.admin
        ? { id: "admin_off", label: m.removeAdministratorRights, icon: <ShieldOff size={16} />, isDisabled: lastAdmin,
            ...(lastAdmin ? { description: m.onlyAdministrator } : {}) }
        : { id: "admin_on", label: m.makeAdministrator, icon: <Shield size={16} />, isDisabled: !u.enabled },
      { id: "password", label: m.resetPassword, icon: <RectangleEllipsis size={16} /> },
      { id: "two_step", label: m.resetTwoStep, icon: <Smartphone size={16} /> },
      { id: "sign_out", label: m.signOutEverywhere, icon: <LogOut size={16} /> },
      "-",
      u.enabled
        ? { id: "off", label: m.switchAccountOff, icon: <UserRoundX size={16} />, isDisabled: self || lastAdmin,
            ...(self ? { description: m.notForOwnAccount } : lastAdmin ? { description: m.onlyAdministrator } : {}) }
        : { id: "on", label: m.switchAccountOn, icon: <UserRoundCheck size={16} /> },
      // Deleting is a second step, once the account is off (decision, 29 October).
      { id: "delete", label: m.deleteAccount, icon: <Trash size={16} />, isDisabled: self || u.enabled,
        ...(self ? { description: m.notForOwnAccount } : u.enabled ? { description: messageText({ code: "account.not_switched_off" }, m) } : {}) },
    ];
  };
  const rowMenu = (u: Account) => (
    <ActionMenu aria-label={m.rowActions({ name: u.name })} menuLabel={m.rowActions({ name: u.name })} entries={menu(u)} placement="bottom end"
                className="overview-row-menu" onAction={(id) => setConfirm({ kind: id as Confirm["kind"], user: u })}>
      <Ellipsis size={16} aria-hidden />
    </ActionMenu>
  );
  const face = (u: Account) => <AccountFace user={u} />;
  const columns: TableColumn<Account & { id: string }>[] = [
    { id: "user", label: m.colUser, rowHeader: true, render: face },
    { id: "admin", label: m.colAdministrator, render: (u) => (u.admin ? m.yes : <span className="overview-dim">{m.no}</span>) },
    { id: "last", label: m.colLastSignedIn,
      render: (u) => <span className="overview-dim">{(u.last_sign_in ? whenLabel(u.last_sign_in) : u.last_sign_in_unknown ? m.notSignedInLately : m.neverSignedIn)}</span> },
    { id: "account", label: m.colAccount, render: (u) => (u.enabled ? m.accountOn : <span className="overview-dim">{m.accountOff}</span>) },
    { id: "actions", label: m.colActions, hideLabel: true, width: "48px", render: rowMenu },
  ];

  if (failed != null && !list) {
    return (
      <>
        <Notice icon={failureIcon(failed)} title={m.usersUnavailable}>{canRetry(failed) ? failureTextBesideRetry(failed, m) : failureText(failed)}</Notice>
        {canRetry(failed) && <Button size="small" onPress={load}><RefreshCw size={14} aria-hidden /> {m.tryAgain}</Button>}
      </>
    );
  }
  return (
    <>
      <div className="users-tools">
        <SearchField label={m.userSearch} value={q} onChange={setQ} className="users-search" />
        {!narrow && (
          <FilterSelect label={m.colAccount} value={filter} onChange={(v) => setFilter(v as Filter)} clearLabel={m.clearSearch}
                        options={(["on", "off", "all"] as Filter[]).map((id) => ({ id, label: m.accountFilter[id] }))} />
        )}
        {list && (
          <span className="users-count">
            {over && <TriangleAlert size={14} aria-hidden />}{list.agreement_users ? m.usersCountOf({ n: counted, max: list.agreement_users }) : m.usersCount({ n: counted })}
          </span>
        )}
        <Button variant="secondary" onPress={() => setAdding(true)} aria-label={narrow ? m.addUser : undefined}>
          <UserPlus size={16} aria-hidden />{!narrow && ` ${m.addUser}`}
        </Button>
      </div>

      {!list ? (
        <ul className="admin-checks" aria-busy="true">
          {[0, 1, 2].map((i) => <li key={i} className="admin-check admin-skeleton" aria-hidden><span /><span /></li>)}
        </ul>
      ) : users.length === 1 && !query ? (
        <div className="users-empty"><b>{m.onlyUser}</b></div>
      ) : shown.length === 0 && query ? (
        <p className="caption">{m.noUserFound({ q: q.trim() })} <TextButton link onPress={() => setQ("")}>{m.clearSearch}</TextButton></p>
      ) : shown.length === 0 ? (
        <p className="caption">{m.noAccountsInFilter[filter]}</p>
      ) : narrow ? (
        <ul className="users-list">
          {shown.map((u) => (
            <li key={u.sub}>
              {face(u)}
              <span className="users-list-meta overview-dim">
                {[u.admin ? m.administrator : "", u.enabled ? ((u.last_sign_in ? whenLabel(u.last_sign_in) : u.last_sign_in_unknown ? m.notSignedInLately : m.neverSignedIn)) : m.accountOff]
                  .filter(Boolean).join(" · ")}
              </span>
              {rowMenu(u)}
            </li>
          ))}
        </ul>
      ) : (
        <DataTable label={m.adminUsers} columns={columns} rows={shown.map((u) => ({ ...u, id: u.sub }))} />
      )}
      {list && <p className="caption">{m.offDontCount}</p>}

      <section aria-labelledby="sign-ins" className="users-events">
        <h2 id="sign-ins" className="label">{m.signInsAndChanges}</h2>
        {events && events.length > 0 && (
          <table className="users-events-table">
            <tbody>
              {events.map((e, i) => (
                <tr key={i}>
                  <td className="overview-dim">{whenLabel(e.at)}</td>
                  <td>{e.name || m.unknownAccount}</td>
                  <td>{accountEventText(e, m)}</td>
                </tr>
              ))}
            </tbody>
            {/* what belongs to the whole log: how long it is kept, and the way to the rest (an ink link) */}
            {/* "Show all" at the right of the footer, as on boards B03 and D11; only when there is more */}
            <tfoot className="ui-foot"><tr>
              <td colSpan={2}>{m.kept180Days}</td>
              <td className="users-events-more">
                {!allEvents && events.length >= limits.accounts.first_events && <TextButton onPress={() => setAllEvents(true)}>{m.showAll}</TextButton>}
              </td>
            </tr></tfoot>
          </table>
        )}
        {!(events && events.length > 0) && <p className="caption">{m.kept180Days}</p>}
      </section>

      {/* board B03: what this page doesn't cover, in the sign-in service's own console (the office's network only) */}
      {consoleUrl && (
        <p className="caption admin-console-line">
          {/* "Advanced:" as plain text, the link after it (board B03) */}
          {m.signInConsoleLead}{" "}
          <LinkButton href={consoleUrl} variant="text" newTab>{m.signInConsole} <ExternalLink size={13} aria-hidden /></LinkButton>
        </p>
      )}

      <AddUserDialog open={adding} counted={counted} max={list?.agreement_users ?? null} onClose={() => setAdding(false)}
                     onAdded={(t) => { setAdding(false); setTemporary(t); load(); }} />
      <TemporaryDialog temporary={temporary} onClose={() => setTemporary(null)} />
      <ConfirmDialog confirm={confirm} me={me} onClose={() => setConfirm(null)} onTemporary={setTemporary}
                     onDone={(lostAdministration) => { setConfirm(null); if (lostAdministration) onLostAdministration(); else load(); }} />
    </>
  );
}

export function accountEventText(e: AccountEvent, m: ReturnType<typeof useT>) {
  if (e.kind === "sign_in_failed") {
    return <span className="status-warn"><TriangleAlert size={13} aria-hidden /> {worded(m.signInFailed, e.reason ?? "other", m.signInFailed.other)}</span>;
  }
  const what = worded(m.accountEvent, e.kind, null);
  // a newer server's kind: a whole neutral sentence, never "Not known to this version by Ines" (#159)
  if (what === null) return e.by ? m.eventUnknown({ who: e.by }) : m.unknownValue;
  return e.by ? m.byWhom({ what, who: e.by }) : what;
}

function AddUserDialog({ open, counted, max, onClose, onAdded }: {
  open: boolean; counted: number; max: number | null; onClose: () => void; onAdded: (t: TemporaryPassword) => void;
}) {
  const m = useT();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [admin, setAdmin] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure>(null);
  useEffect(() => { if (open) { setName(""); setEmail(""); setAdmin(false); setError(null); } }, [open]);
  const check = () => {
    const errors: Record<string, string> = {};
    if (!name.trim()) errors.name = m.required;
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim())) errors.email = m.required;
    return errors;
  };
  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      onAdded(await addAccount(name.trim(), email.trim(), admin));
    } catch (e) {
      setError(e);  // its code's words, as the registry has them (account.email_exists: suveryn-tracker#156)
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog isOpen={open} onClose={onClose} busy={busy} kind="form" title={m.addUser} closeLabel={m.close}
            {...dialogFailure(error)} primary={{ label: m.add, form: "add-user" }} cancel={{ label: m.cancel }}>
      <Form id="add-user" check={check} onValid={add} className="case-form">
        <TextField name="name" label={m.userName} value={name} onChange={setName} autoFocus maxLength={limits.accounts.name_chars} />
        <TextField name="email" type="email" label={m.userEmail} value={email} onChange={setEmail} maxLength={limits.accounts.email_chars} />
        <Checkbox name="admin" checked={admin} onChange={setAdmin}>
          {m.colAdministrator}<span className="ui-hint user-hint">{m.canOpenAdministration}</span>
        </Checkbox>
        {max !== null && counted + 1 > max
          ? <Notice icon={<TriangleAlert size={16} />}>{m.overAgreement({ n: counted + 1, max })}</Notice>
          : <p className="caption">{m.temporaryPasswordNote}</p>}
      </Form>
    </Dialog>
  );
}

function TemporaryDialog({ temporary, onClose }: { temporary: TemporaryPassword | null; onClose: () => void }) {
  const m = useT();
  const t = temporary;
  const text = t ? [m.labelValue({ label: m.address, value: t.address }), m.labelValue({ label: m.signInWith, value: t.user.username }), m.labelValue({ label: m.temporaryPassword, value: t.password })].join("\n") : "";
  const [copied, setCopied] = useState(false);
  return (
    // Seen once: Done is the only way out (no ×); Escape still closes it.
    <Dialog isOpen={t !== null} onClose={onClose} kind="information" title={t ? m.passThisOn({ name: t.user.name }) : ""}
            helpers={[
              { label: copied ? m.copied : m.copy, icon: <Copy size={16} aria-hidden />,
                onPress: () => { navigator.clipboard.writeText(text).then(() => setCopied(true), () => { /* not allowed */ }); } },
              { label: m.print, icon: <Printer size={16} aria-hidden />, onPress: () => window.print() },
            ]}
            primary={{ label: m.done, onPress: () => { setCopied(false); onClose(); } }}>
      {t && (
        <div className="temporary-password">
          <dl>
            <dt>{m.address}</dt><dd>{t.address}</dd>
            <dt>{m.signInWith}</dt><dd>{t.user.username}</dd>
            <dt>{m.temporaryPassword}</dt><dd className="temporary-password-value">{t.password}</dd>
          </dl>
          <p className="caption">{m.seenOnce}</p>
        </div>
      )}
    </Dialog>
  );
}

function ConfirmDialog({ confirm, me, onClose, onDone, onTemporary }: {
  confirm: Confirm | null; me: string; onClose: () => void; onDone: (lostAdministration: boolean) => void;
  onTemporary: (t: TemporaryPassword) => void;
}) {
  const m = useT();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure>(null);
  const [cases, setCases] = useState<AdminCase[] | null>(null);
  const [heirs, setHeirs] = useState<Record<string, string>>({});
  const [people, setPeople] = useState<Account[]>([]);
  const [goes, setGoes] = useState<AccountDeletion | null>(null);
  const c = confirm;
  useEffect(() => {
    setError(null);
    setHeirs({});
    setCases(null);
    setGoes(null);
    if (c?.kind === "delete") accountDeletion(c.user.sub).then(setGoes).catch((e: unknown) => setError(e));
    if (c?.kind === "off") {
      listAdminCases().then((all) => setCases(all.filter((k) => k.manager === c.user.sub))).catch(() => setCases([]));
      listAccounts().then((l) => setPeople(l.users.filter((u) => u.enabled && u.sub !== c.user.sub))).catch(() => setPeople([]));
    }
  }, [c]);
  const managed = cases ?? [];
  const run = async () => {
    if (!c) return;
    setBusy(true);
    setError(null);
    try {
      const sub = c.user.sub;
      if (c.kind === "admin_on" || c.kind === "admin_off") await setAccountAdmin(sub, c.kind === "admin_on");
      if (c.kind === "password") onTemporary(await resetAccountPassword(sub));
      if (c.kind === "two_step") await resetAccountTwoStep(sub);
      if (c.kind === "sign_out") await signAccountOut(sub);
      if (c.kind === "on") await setAccountEnabled(sub, true);
      if (c.kind === "delete") await deleteAccount(sub);
      if (c.kind === "off") {
        for (const k of managed) await handOver(k.id, heirs[k.id]);
        await setAccountEnabled(sub, false);
      }
      onDone(c.kind === "admin_off" && sub === me);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const named = useMemo(() => c?.user.name ?? "", [c]);
  if (!c) return null;
  const self = c.user.sub === me;
  // risky: the focus starts on Cancel (docs/design/chat-ui.md, "Dialogs").
  const text: Record<Confirm["kind"], { title: string; body?: string; action: string; busy: string; risky?: boolean }> = {
    admin_on: { title: m.makeAdministrator, body: m.canOpenAdministration, action: m.makeAdministrator, busy: m.saving },
    admin_off: { title: self ? m.youNoLongerAdminTitle : m.noLongerAdminTitle({ name: named }),
                 body: self ? m.administrationClosesForYou : m.noLongerOpensAdministration({ name: named }), action: m.removeRights, busy: m.saving },
    password: { title: m.resetPasswordTitle({ name: named }), body: m.resetPasswordBody, action: m.reset, busy: m.resetting, risky: true },
    two_step: { title: m.resetTwoStepTitle({ name: named }), body: m.resetTwoStepBody({ name: named }), action: m.reset, busy: m.resetting, risky: true },
    sign_out: { title: m.signOutTitle({ name: named }), body: m.signOutBody({ name: named }), action: m.signOutEverywhere, busy: m.signingOut, risky: true },
    off: { title: m.switchOffTitle({ name: named }), body: managed.length ? m.chooseTakeOver({ n: managed.length }) : m.conversationsStay,
           action: managed.length ? m.handOverAndSwitchOff : m.switchOff, busy: m.switching, risky: true },
    on: { title: m.switchOnTitle({ name: named }), body: m.switchOnBody, action: m.switchAccountOn, busy: m.switching },
    delete: { title: m.deleteAccountTitle({ name: named }), action: m.deleteAccountAction, busy: m.deleting, risky: true },
  };
  const waiting = (c.kind === "off" && (cases === null || managed.some((k) => !heirs[k.id]))) || (c.kind === "delete" && goes === null);
  return (
    <Dialog isOpen onClose={onClose} busy={busy} kind="confirmation" risky={text[c.kind].risky} title={text[c.kind].title}
            {...dialogFailure(error)} cancel={{ label: m.cancel }}
            primary={{ label: text[c.kind].action, onPress: () => void run(), disabled: waiting, busyLabel: text[c.kind].busy }}>
      {text[c.kind].body && <p>{text[c.kind].body}</p>}
      {c.kind === "delete" && goes && (
        <>
          <p>{m.deleteAccountGoes({ documents: goes.documents, conversations: goes.conversations })}</p>
          <p>{m.deleteAccountStays({ shared: goes.shared_conversations })}</p>
        </>
      )}
      {c.kind === "off" && managed.length > 0 && (
        <table className="handover-table">
          <thead><tr><th scope="col">{m.colCase}</th><th scope="col">{m.colNewManager}</th></tr></thead>
          <tbody>
            {managed.map((k) => (
              <tr key={k.id}>
                <th scope="row"><Folder size={13} aria-hidden /> <b>{k.reference}</b> {k.name}</th>
                <td>
                  <SelectField name={`heir-${k.id}`} label={m.colNewManager} hideLabel size="small" value={heirs[k.id] ?? ""}
                               placeholder={m.chooseSomeone} onChange={(v) => setHeirs({ ...heirs, [k.id]: v })}
                               options={people.map((p) => ({ id: p.sub, label: p.name }))} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Dialog>
  );
}

/** An error's text as a sentence of its own: a capital first, a full stop last (VM check of 28 October, finding 11). */

/** A row's person: their picture (or initials) with the administrator's badge, their name and e-mail
 * (suveryn-tracker#331: the picture as every other list of people shows it). */
export function AccountFace({ user: u }: { user: Account }) {
  const m = useT();
  return (
    <span className="user-cell" data-off={!u.enabled || undefined}>
      <Avatar name={u.name} sub={u.sub} etag={u.avatar} admin={u.admin} adminLabel={m.administrator} size="small" />
      <span className="user-names"><b>{u.name}</b><span className="overview-dim">{u.email || u.username}</span></span>
    </span>
  );
}
