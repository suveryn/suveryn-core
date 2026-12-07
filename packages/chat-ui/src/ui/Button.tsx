/**
 * Buttons (suveryn-tracker#44). React Aria's Button: Enter and Space, touch and mouse behave the same,
 * and focus shows only for the keyboard. Styled in ui.css through its data-* states
 * ([data-hovered], [data-pressed], [data-focus-visible], [data-disabled]) and data-variant.
 */
import type { ReactNode, RefObject } from "react";
import { Button as AriaButton, type ButtonProps as AriaButtonProps } from "react-aria-components";
import { Tip } from "./tooltip";

export type ButtonProps = Omit<AriaButtonProps, "className" | "children"> & {
  /** primary: the one main action on a screen (accent fill). secondary: outlined. quiet: no border.
   *  plain: React Aria's behaviour with no look of its own, for a screen's own pieces (a citation
   *  marker, a chip); `className` gives the look. */
  variant?: "primary" | "secondary" | "quiet" | "plain";
  /** regular: 44px, for forms (the setup, dialogs). small: 32px, for toolbars and compact forms,
   *  the same height as small fields (ui.css, "sizes"). */
  size?: "regular" | "small";
  className?: string;
  children?: ReactNode;
  /** Its tooltip (tooltip.tsx): its own name, for a button whose content doesn't say it. */
  title?: string;
  /** The element whose text is the label: the tooltip shows only while it is cut off (a row in a list). */
  titleWhenCut?: RefObject<HTMLElement | null>;
};

export function Button({ variant = "secondary", size = "regular", className, title, titleWhenCut, ...props }: ButtonProps) {
  return (
    <Tip text={title} cutOff={titleWhenCut}>
      {variant === "plain" ? <AriaButton {...props} className={className} />
        : <AriaButton {...props} data-variant={variant} data-size={size === "small" ? "small" : undefined}
                      className={cx("ui-button", className)} />}
    </Tip>
  );
}

/** A button that reads as a text link, for a quiet action in a line (Show more, Change). Never a
 *  dialog's way out or one of its actions: Dialog lays those out by role (docs/design/chat-ui.md,
 *  "Dialogs"). There is no danger variant: the brand has no danger colour. `link` gives it the look
 *  of a link in running text (accent ink, underlined): Edit on the setup's summary, Replace a file. */
export function TextButton({ link, className, title, ...props }: Omit<ButtonProps, "variant" | "size" | "titleWhenCut"> & { link?: boolean }) {
  return <Tip text={title}><AriaButton {...props} className={cx(link ? "ui-link-button" : "ui-text-button", className)} /></Tip>;
}

/** A button with only an icon. `label` is its name for screen readers and its tooltip. `size`: normal 36px, compact
 *  32px (a row of small buttons: an answer's actions), small 28px (ui.css, "sizes"). */
export function IconButton({ label, size = "normal", className, ...props }:
  Omit<ButtonProps, "variant" | "size" | "title" | "titleWhenCut" | "aria-label"> & { label: string; size?: "normal" | "compact" | "small" }) {
  return (
    <Tip text={label}>
      <AriaButton {...props} aria-label={label} className={cx("ui-icon-button", className)}
                  data-size={size === "normal" ? undefined : size} />
    </Tip>
  );
}

/** Class names joined, the empty ones left out. */
export function cx(...names: (string | false | null | undefined)[]): string {
  return names.filter(Boolean).join(" ");
}
