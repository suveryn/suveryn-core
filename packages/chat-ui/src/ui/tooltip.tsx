/**
 * A tooltip (docs/design/chat-ui.md §1, "Tooltips"; suveryn-tracker#308): React Aria's, so it shows on hover and on
 * keyboard focus, stays while the pointer is on it and Escape closes it (WCAG 2.2, 1.4.13), which the browser's `title`
 * attribute never did for the keyboard. It only
 * names a control (or adds its shortcut): its text is the control's own label, never something a person needs.
 * The kit's buttons use it (Button.tsx); a screen doesn't use it directly. Text that is cut off isn't a control and
 * keeps `title`.
 */
import { useEffect, useState, type ReactElement } from "react";
import { flushSync } from "react-dom";
import { Tooltip as AriaTooltip, TooltipTrigger } from "react-aria-components";

/** `children` is one focusable React Aria control; without `text` it is returned as it is. */
export function Tip({ text, children }: { text?: string | null; children: ReactElement }) {
  const [open, setOpen] = useState(false);
  // Escape closes the tooltip and still does what it does on the screen (stops an answer, closes a dialog), in one
  // press. React Aria's trigger would keep the key to itself while a tooltip is open (it stops it on the document);
  // closing here first, on the window and at once, takes its listener away before the key gets there.
  useEffect(() => {
    if (!open) return;
    const close = (e: KeyboardEvent) => { if (e.key === "Escape") flushSync(() => setOpen(false)); };
    window.addEventListener("keydown", close, true);
    return () => window.removeEventListener("keydown", close, true);
  }, [open]);
  if (!text) return children;
  return (
    <TooltipTrigger delay={600} isOpen={open} onOpenChange={setOpen}>
      {children}
      <AriaTooltip className="ui-tooltip" offset={6}>{text}</AriaTooltip>
    </TooltipTrigger>
  );
}
