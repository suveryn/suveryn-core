// The brand's colours and corners, and nothing else, in every stylesheet (docs/design/chat-ui.md, section 1).
// Runs in `npm test`. Stylelint's own rules only. It can't see a brand colour used for the wrong thing: a reviewer does.
// An exception for one line is a `stylelint-disable-next-line <rule> -- <why>` beside it; the few that hold everywhere are below.
import { readFileSync } from "node:fs";

const TOKENS = "src/styles/tokens.css";  // generated from suveryn-brand; the one place a colour is written out
const names = [...new Set(readFileSync(TOKENS, "utf8").match(/(?<=^\s*)--[\w-]+(?=:)/gm))];

const token = "write a token, var(--…), or one made see-through, oklch(from var(--…) l c h / 0.12)";
const corner = "write var(--radius-…): sm, notice (a notice box only), md, lg or pill; a circle 50%, an avatar 25%; under 5 px a plain 2px, 3px or 4px";

/** @type {import("stylelint").Config} */
export default {
  ignoreFiles: [TOKENS],
  referenceFiles: [TOKENS, "src/**/*.css"],
  reportDescriptionlessDisables: true,
  reportNeedlessDisables: true,
  reportInvalidScopeDisables: true,
  rules: {
    "color-no-hex": [true, { message: `A colour code: ${token}` }],
    "color-named": ["never", { message: `A colour by name: ${token}` }],
    "function-disallowed-list": [
      ["/^(rgba?|hsla?|hwb|lab|lch|oklab|color|color-mix|device-cmyk|light-dark|contrast-color)$/i",
       "/^(hue-rotate|invert|sepia|saturate|brightness|contrast|grayscale)$/i"],
      { message: `A colour from outside the tokens: ${token}` }],
    "declaration-property-value-disallowed-list": [{
      "/.*/": [
        "/oklch\\((?!from var\\(--[a-z0-9-]+\\) l c h( \\/ [0-9.]+)?\\))/i",
        "/url\\(\\s*[\"']?data:/i",  // a picture written into the stylesheet carries its own colours
        // a second choice would hide a token that doesn't exist; --badge-surface has one: only a page with a colour of its own sets it
        "/var\\(\\s*--(?!badge-surface\\s*,)[\\w-]+\\s*,/i",
      ],
      // the system's colours, today's names and the old ones (CSS Color 4, sections 6.2 and appendix A); `transition: background` names a property
      "/^(?!transition|animation|will-change)/i": [
        "/(?<![\\w-])(canvas(text)?|linktext|visitedtext|activetext|button(face|text|border)|field(text)?|highlight(text)?|selecteditem(text)?|mark(text)?|graytext|accentcolor(text)?)(?![\\w-])/i",
        "/(?<![\\w-])((in)?active(border|caption)|(in)?activecaptiontext|captiontext|appworkspace|background|buttonhighlight|buttonshadow|infobackground|infotext|menu|menutext|scrollbar|threed(darkshadow|face|highlight|lightshadow|shadow)|window|windowframe|windowtext)(?![\\w-])/i",
      ],
    }, { message: `Not a token as it is: ${token}` }],
    "declaration-property-value-allowed-list": [{
      "/radius$/i": ["/^((var\\(--radius-(sm|notice|md|lg|pill)\\)|0|[234]px|25%|50%|inherit)( |$))+$/"],
    }, { message: `Not a corner of the brand: ${corner}` }],
    "property-disallowed-list": [names, { message: "A token keeps the brand's value: change suveryn-brand and re-sync" }],
    "no-unknown-custom-properties": [true, { message: "No such token in tokens.css (or variable in our stylesheets)" }],
  },
};
