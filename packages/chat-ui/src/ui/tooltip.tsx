/**
 * A tooltip (docs/design/chat-ui.md §1, "Tooltips"; suveryn-tracker#308): React Aria's, so it shows on hover and on
 * keyboard focus and Escape closes it, which the browser's `title` attribute never did for the keyboard. It only
 * names a control (or adds its shortcut): its text is the control's own label, never something a person needs.
 * The kit's buttons use it (Button.tsx); a screen doesn't use it directly. Text that is cut off isn't a control and
 * keeps `title`.
 */
import type { ReactElement } from "react";
import { Tooltip as AriaTooltip, TooltipTrigger } from "react-aria-components";

/** `children` is one focusable React Aria control; without `text` it is returned as it is. */
export function Tip({ text, children }: { text?: string | null; children: ReactElement }) {
  if (!text) return children;
  return (
    <TooltipTrigger delay={600} closeDelay={0}>
      {children}
      <AriaTooltip className="ui-tooltip" offset={6}>{text}</AriaTooltip>
    </TooltipTrigger>
  );
}
