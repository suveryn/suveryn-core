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
import { besideRetry, failureOf, noticeOf, type NoticeLook } from "../lib/messages";
import { InlineNotice, TextButton } from "../ui";

/** What a screen keeps of a failure: the failure itself, or a sentence of its own. */
export type Failure = unknown;

/** A failure in a screen's own words around it ("The settings weren't saved: …"), keeping what it carries. */
export const said = (failure: unknown, words: string): Error => new Error(words, { cause: failure });

/** The words a failure is shown in: its own sentence, or its message (already in the reader's language). */
export const failureText = (failure: Failure): string =>
  typeof failure === "string" ? failure : (failure as Error | null)?.message ?? "";

const ICON: Record<NoticeLook["icon"], typeof CircleAlert> = { alert: CircleAlert, down: CloudOff, warning: TriangleAlert };
/** A look's icon, at a line's size (14) or a box's (16). */
export const lookIcon = (look: NoticeLook, size = 14): ReactNode => { const Icon = ICON[look.icon]; return <Icon size={size} />; };

/** A failure's icon at a box's size (a page that couldn't be read, in the kit's `Notice`). */
export const failureIcon = (failure: Failure, size = 16): ReactNode => lookIcon(noticeOf(failureOf(failure)), size);

/** A failure a screen knows the kind of, in its own words: a part that didn't answer is `unavailable`, an answer nobody
 *  planned for is `internal` (as the gateway would say them). */
export const failureAs = (kind: "unavailable" | "internal", words: string): Error =>
  Object.assign(new Error(words), { problem: { kind, code: kind === "unavailable" ? "system.unavailable" : "system.internal", params: {} } });

/** Whether Try again is offered for a failure: the registry says trying again can help. */
export const canRetry = (failure: Failure): boolean => noticeOf(failureOf(failure)).retry;

/** A failure's words beside a control that tries again: without "try again", which the control says (#312). */
export const failureTextBesideRetry = (failure: Failure, m: Parameters<typeof besideRetry>[2], text = failureText(failure)): string =>
  besideRetry(text, failureOf(failure), m);

/** A failure under what it concerns; `onRetry`, where the screen has something to try again, is offered as Try again
 *  when the registry says it can help, and the sentence then leaves trying again to it. */
export function FailureNotice({ failure, onRetry, className, children }: {
  failure: Failure; onRetry?: () => void; className?: string; children?: ReactNode;
}) {
  const m = useT();
  const look = noticeOf(failureOf(failure));
  return (
    <InlineNotice icon={lookIcon(look)} tone={look.tone} alert={look.tone === "error"} status={look.tone === "note"} className={className}>
      {look.retry && onRetry
        ? <span className="failure-line"><span>{typeof (children ?? "") === "string" ? failureTextBesideRetry(failure, m, (children as string | undefined) ?? failureText(failure)) : children}</span>
            <TextButton link onPress={onRetry}>{m.tryAgain}</TextButton></span>
        : children ?? failureText(failure)}
    </InlineNotice>
  );
}

/** A dialog's failure as the kit's `Dialog` takes it: its words, its tone and its icon. */
export function dialogFailure(failure: Failure): { error: string | undefined; errorTone: NoticeLook["tone"]; errorIcon: ReactNode } {
  const look = noticeOf(failureOf(failure));
  return { error: failure == null ? undefined : failureText(failure) || undefined, errorTone: look.tone, errorIcon: lookIcon(look) };
}

/** The line above the conversation (App): the same rule, in the banner's own place. */
export function FailureBanner({ failure }: { failure: Failure }) {
  const look = noticeOf(failureOf(failure));
  return (
    <p className="banner" data-tone={look.tone} role={look.tone === "error" ? "alert" : "status"}>
      <span className="banner-icon" aria-hidden>{lookIcon(look)}</span> {failureText(failure)}
    </p>
  );
}
