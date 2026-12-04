/**
 * A failure on a screen, said by what the person can do (suveryn-tracker#156; the founder's choice, "Icon + ink, calm
 * when down"): the message it carries decides the icon, full or calm ink, and whether Try again is offered
 * (`lib/messages.ts`, `noticeOf`), never the HTTP status. A screen keeps the failure itself (the gateway's error, or
 * its own sentence; words of its own around a failure as `new Error(words, { cause })`) and shows it here, or in a
 * dialog through `dialogFailure`.
 */
import type { ReactNode } from "react";
import { CircleAlert, CloudOff, TriangleAlert } from "lucide-react";
import { useT } from "../i18n";
import { failureOf, noticeOf, type NoticeLook } from "../lib/messages";
import { InlineNotice, TextButton } from "../ui";

/** What a screen keeps of a failure: the failure itself, or a sentence of its own. */
export type Failure = unknown;

/** A failure in a screen's own words around it ("The settings weren't saved: …"), keeping what it carries. */
export const said = (failure: unknown, words: string): Error => new Error(words, { cause: failure });

/** The words a failure is shown in: its own sentence, or its message (already in the reader's language). */
export const failureText = (failure: Failure): string =>
  typeof failure === "string" ? failure : (failure as Error | null)?.message ?? "";

const ICONS: Record<NoticeLook["icon"], ReactNode> = {
  alert: <CircleAlert size={14} />, down: <CloudOff size={14} />, warning: <TriangleAlert size={14} />,
};

/** A failure's icon at a box's size (a page that couldn't be read, in the kit's `Notice`). */
export function failureIcon(failure: Failure, size = 16): ReactNode {
  const icon = noticeOf(failureOf(failure)).icon;
  return icon === "down" ? <CloudOff size={size} /> : icon === "warning" ? <TriangleAlert size={size} /> : <CircleAlert size={size} />;
}

/** Whether Try again is offered for a failure: the registry says trying again can help. */
export const canRetry = (failure: Failure): boolean => noticeOf(failureOf(failure)).retry;

/** A failure under what it concerns; `onRetry`, where the screen has something to try again, is offered as Try again
 *  when the registry says it can help. */
export function FailureNotice({ failure, onRetry, className, children }: {
  failure: Failure; onRetry?: () => void; className?: string; children?: ReactNode;
}) {
  const m = useT();
  const look = noticeOf(failureOf(failure));
  return (
    <InlineNotice icon={ICONS[look.icon]} tone={look.tone} alert={look.tone === "error"} status={look.tone === "note"} className={className}>
      {children ?? failureText(failure)}
      {look.retry && onRetry && <> <TextButton link onPress={onRetry}>{m.tryAgain}</TextButton></>}
    </InlineNotice>
  );
}

/** A dialog's failure as the kit's `Dialog` takes it: its words, its tone and its icon. */
export function dialogFailure(failure: Failure): { error: string | undefined; errorTone: NoticeLook["tone"]; errorIcon: ReactNode } {
  const look = noticeOf(failureOf(failure));
  return { error: failure == null ? undefined : failureText(failure) || undefined, errorTone: look.tone, errorIcon: ICONS[look.icon] };
}

/** The line above the conversation (App): the same rule, in the banner's own place. */
export function FailureBanner({ failure }: { failure: Failure }) {
  const look = noticeOf(failureOf(failure));
  return (
    <p className="banner" data-tone={look.tone} role={look.tone === "error" ? "alert" : "status"}>
      <span className="banner-icon" aria-hidden>{ICONS[look.icon]}</span> {failureText(failure)}
    </p>
  );
}
