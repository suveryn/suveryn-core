/**
 * The conversation menu's two dialogs (docs/design/chat-ui.md §4): *Rename* and *Move to a case*. The
 * server decides (routes/conversations.py); these only ask, and say what went wrong.
 */
import { FolderInput, Pencil, Pin, PinOff, Trash } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { moveConversation, renameConversation, type Case, type ConversationSummary } from "../api";
import { useT } from "../i18n";
import { listedTitle } from "../lib/conversations";
import { conversationActions, moveTargets, type ConversationAction } from "../lib/conversationActions";
import { Dialog, Form, SelectField, TextField, type MenuEntry } from "../ui";
import { type Failure, dialogFailure, said } from "./FailureNotice";
import { limits } from "../generated/limits";

const MAX_TITLE = limits.conversation.title_chars;

/** A conversation's menu (the column's rows and the overview's), from lib/conversationActions.ts: *Pin*
 *  or *Unpin*, *Rename*, *Move to a case*, then *Delete* apart. Disabled, never hidden. */
export function conversationMenu(c: ConversationSummary, me: string | undefined, m: ReturnType<typeof useT>): MenuEntry[] {
  const icons: Record<ConversationAction, ReactNode> = {
    pin: <Pin size={16} />, unpin: <PinOff size={16} />, rename: <Pencil size={16} />,
    move: <FolderInput size={16} />, delete: <Trash size={16} />,
  };
  const labels: Record<ConversationAction, string> = {
    pin: m.pin, unpin: m.unpin, rename: m.rename, move: m.moveToCase, delete: m.delete,
  };
  const entries: MenuEntry[] = [];
  for (const a of conversationActions(c, me)) {
    if (a.id === "delete") entries.push("-");
    entries.push({ id: a.id, label: labels[a.id], icon: icons[a.id], isDisabled: a.disabled,
                   ...(a.reason === "followsCase" ? { description: m.pinCaseInstead } : {}) });
  }
  return entries;
}

export function RenameConversationDialog({ conversation, onDone, onCancel }: {
  conversation: ConversationSummary | null; onDone: (c: ConversationSummary) => void; onCancel: () => void;
}) {
  const m = useT();
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure>(null);
  useEffect(() => {
    if (conversation) { setTitle(conversation.title ?? ""); setError(null); setBusy(false); }
  }, [conversation]);
  const check = (): Record<string, string> => (title.trim() ? {} : { title: m.required });
  const save = async () => {
    if (!conversation) return;
    setBusy(true);
    setError(null);
    try {
      onDone(await renameConversation(conversation.id, title.trim()));
    } catch (e) {
      setError(said(e, m.renameFailed({ why: (e as Error).message })));
      setBusy(false);
    }
  };
  return (
    <Dialog isOpen={!!conversation} onClose={onCancel} busy={busy} kind="form" title={m.renameTitle} closeLabel={m.close} {...dialogFailure(error)}
            primary={{ label: m.save, form: "rename-conversation", busyLabel: m.saving }} cancel={{ label: m.cancel }}>
      <Form id="rename-conversation" check={check} onValid={save} className="case-form">
        <TextField name="title" label={m.renameLabel} value={title} onChange={setTitle} autoFocus maxLength={MAX_TITLE} />
      </Form>
    </Dialog>
  );
}

export function MoveConversationDialog({ conversation, cases, onDone, onCancel }: {
  conversation: ConversationSummary | null; cases: Case[]; onDone: (c: ConversationSummary) => void; onCancel: () => void;
}) {
  const m = useT();
  const targets = moveTargets(cases);
  const [target, setTarget] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure>(null);
  useEffect(() => {
    if (conversation) { setTarget(""); setError(null); setBusy(false); }
  }, [conversation]);
  const chosen = target || targets[0]?.id || "";
  const move = async () => {
    if (!conversation || !chosen) return;
    setBusy(true);
    setError(null);
    try {
      onDone(await moveConversation(conversation.id, chosen));
    } catch (e) {
      setError(said(e, m.moveFailed({ why: (e as Error).message })));
      setBusy(false);
    }
  };
  return (
    <Dialog isOpen={!!conversation} onClose={onCancel} busy={busy} kind="form" closeLabel={m.close} {...dialogFailure(error)}
            title={conversation ? m.moveTitle({ title: listedTitle(conversation) }) : m.moveToCase} cancel={{ label: m.cancel }}
            primary={targets.length > 0 ? { label: m.moveButton, onPress: move, busyLabel: m.moving } : undefined}>
      {targets.length > 0
        ? <SelectField name="case" label={m.moveLabel} value={chosen} onChange={setTarget}
                       options={targets.map((c) => ({ id: c.id, label: `${c.reference} ${c.name}` }))} />
        : <p>{m.moveNoCase}</p>}
      <p className="caption">{targets.find((c) => c.id === chosen)?.confidential ? m.moveHintConfidential : m.moveHint}</p>
    </Dialog>
  );
}
