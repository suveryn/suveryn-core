// The administrator's users overview shows each person's picture, as every other list of people does (suveryn-tracker#331).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { Account } from "../api";
import { AccountFace } from "./AdminUsers";

const bob: Account = { sub: "u-bob", username: "bob@kantoor.test", name: "Bob Peeters", email: "bob@kantoor.test", admin: false,
  enabled: true, last_sign_in: null, last_sign_in_unknown: false, avatar: null };

describe("a row of the users overview", () => {
  it("shows the person's picture by its ETag, so a new one shows at once", () => {
    expect(renderToStaticMarkup(<AccountFace user={{ ...bob, avatar: "e1" }} />)).toContain('src="/v1/users/u-bob/avatar?v=e1"');
  });

  it("shows initials without a picture", () => {
    const html = renderToStaticMarkup(<AccountFace user={bob} />);
    expect(html).not.toContain("<img");
    expect(html).toContain("BP");
  });
});
