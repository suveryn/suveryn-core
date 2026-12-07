/**
 * A tooltip (docs/design/chat-ui.md §1, "Tooltips"; suveryn-tracker#308): React Aria's, so it shows on hover and on
 * keyboard focus, which the browser's `title` attribute never did for the keyboard. It only names a control (or adds
 * its shortcut): its text is the control's own label, never something a person needs. The kit's buttons use it
 * (Button.tsx); a screen doesn't use it directly. Text that is cut off isn't a control and keeps `title`.
 *
 * Two things here are the kit's own, because React Aria's tooltip does neither (WCAG 2.2, 1.4.13 asks for both a
 * tooltip that stays under the pointer and one that Escape dismisses):
 * - It never takes a click. It stays while the pointer is on it, but by where the pointer is, not by catching the
 *   pointer (ui.css: pointer-events: none), so a control it covers (the row above, in a list) is still pressed.
 * - Escape closes it and still does what it does on the screen (stops an answer, closes a dialog), in one press.
 *   React Aria's trigger would keep the key to itself while a tooltip is open (it stops it on the document);
 *   closing here first, on the window and at once, takes its listener away before the key gets there.
 *
 * A row whose text is its own label (a conversation or a case in the column) shows it only when that text is cut
 * off (`cutOff`, the text's element): then it is the rest of the label; otherwise it would only repeat it, over the
 * row above (suveryn-tracker#332).
 */
import { useEffect, useRef, useState, type ReactElement, type RefObject } from "react";
import { flushSync } from "react-dom";
import { Tooltip as AriaTooltip, TooltipTrigger } from "react-aria-components";

/** The open tooltip's way to close: a second one never shows beside it. */
let closeOpen: (() => void) | null = null;

/** Whether an element's text is cut off (an ellipsis): wider than the room it has, or, kept to its lines
 *  (`-webkit-line-clamp`, a case's row), taller. */
export function isCutOff(el: HTMLElement | null | undefined): boolean {
  return !!el && (el.scrollWidth > el.clientWidth || el.scrollHeight > el.clientHeight);
}

/** Whether a tooltip may open: always, or with `cutOff` only while that element's text is cut off. */
export function mayOpen(cutOff?: RefObject<HTMLElement | null>): boolean {
  return !cutOff || isCutOff(cutOff.current);
}

/** `children` is one focusable React Aria control; without `text` it is returned as it is. With `cutOff`, it shows
 *  only while that element's text is cut off. */
export function Tip({ text, cutOff, children }: { text?: string | null; cutOff?: RefObject<HTMLElement | null>; children: ReactElement }) {
  const [open, setOpen] = useState(false);
  const tip = useRef<HTMLDivElement>(null);
  const pointer = useRef<{ x: number; y: number } | null>(null);  // where the pointer is, while the tooltip is open
  const leaving = useRef(false);                                  // its control let go; it stays for the pointer on it
  const under = () => {
    const r = tip.current?.getBoundingClientRect(), p = pointer.current;
    return !!r && !!p && p.x >= r.left && p.x <= r.right && p.y >= r.top && p.y <= r.bottom;
  };
  const change = (next: boolean) => {
    if (next) {
      if (!mayOpen(cutOff)) return;  // the whole label is on the screen: nothing to add
      if (closeOpen && !open) closeOpen();
      leaving.current = false;
      setOpen(true);
    } else if (under()) leaving.current = true;
    else setOpen(false);
  };
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    closeOpen = close;
    const moved = (e: PointerEvent) => {
      pointer.current = { x: e.clientX, y: e.clientY };
      if (leaving.current && !under()) close();
    };
    const escape = (e: KeyboardEvent) => { if (e.key === "Escape") flushSync(close); };
    window.addEventListener("pointermove", moved, true);
    window.addEventListener("pointerdown", close, true);  // a press anywhere, also on what it covers
    window.addEventListener("keydown", escape, true);
    return () => {
      window.removeEventListener("pointermove", moved, true);
      window.removeEventListener("pointerdown", close, true);
      window.removeEventListener("keydown", escape, true);
      if (closeOpen === close) closeOpen = null;
      pointer.current = null;
      leaving.current = false;
    };
  }, [open]);
  if (!text) return children;
  return (
    <TooltipTrigger delay={600} isOpen={open} onOpenChange={change}>
      {children}
      <AriaTooltip ref={tip} className="ui-tooltip" offset={6}>{text}</AriaTooltip>
    </TooltipTrigger>
  );
}
