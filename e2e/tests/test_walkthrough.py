"""The walk-through: what a VM regression round does by hand, through the browser against the stack
(e2e/README.md). Sign in, a document and a cited answer, a case with a colleague, deed intake to its summary,
Administration, a switched-off account's session ending at once, sign out. The model is the stand-in; what is
tested is everything around it.
"""

from __future__ import annotations

import re
import time

from playwright.sync_api import expect
from suveryn_harness.models import default_id, find
from conftest import (COLLEAGUE, PUBLIC_URL, RUN, account_menu, administration, ask, dialog, new_case, open_case, sign_in, sign_out,
                      upload)

CASE = f"E2E/{int(time.time()) % 100000:05d}"  # new on every run: a reference is unique in the office


def test_sign_in_lands_on_the_welcome_screen(page):
    # a signed-in browser measures the appliance's clock and reports it, through the code generated from the
    # gateway's description (suveryn-tracker#236): here in a real browser against the real gateway
    with page.expect_response(lambda r: r.url.endswith("/v1/clock") and r.request.method == "POST") as reported:
        sign_in(page)
    assert reported.value.status == 204 and set(reported.value.request.post_data_json) == {"offset_ms", "rtt_ms"}
    expect(page.get_by_role("heading", name=re.compile("Welcome, Nora"))).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Model and thinking: " + re.escape(find(default_id()).name)))).to_be_visible()


def test_a_document_is_read_and_an_answer_cites_it(page, deed):
    sign_in(page)
    upload(page, deed)
    # the trap deed carries text addressed to an AI: the card says so before anyone asks
    expect(page.get_by_text(re.compile("text addressed to an AI")).first).to_be_visible()
    text = ask(page, "Wat is de koopprijs?")
    assert "EUR 1.275.000,00" in text
    expect(page.get_by_text(re.compile(r"^Sources:"))).to_be_visible()
    # the SourceRef under the answer names the file and its page; pressing it opens the source
    source = page.get_by_role("button", name=re.compile(r"Source \d+: akte-testdorp\.pdf, page \d+"))
    assert source.count() >= 1
    source.first.click()
    expect(page.get_by_text("De koopprijs bedraagt EUR 1.275.000,00").first).to_be_visible()
    # the panel opens the file as uploaded, a PDF at the cited page (board G11)
    opener = page.get_by_role("link", name=re.compile(r"^Open document at p\. \d+$"))
    expect(opener).to_be_visible()
    href = opener.get_attribute("href")
    assert re.fullmatch(r"/v1/documents/[0-9a-f-]+/original#page=\d+", href) and opener.get_attribute("target") == "_blank"
    got = page.request.get(href.split("#")[0])
    assert got.status == 200 and got.headers["content-type"] == "application/pdf" and got.body() == deed.read_bytes()
    assert got.headers["content-disposition"].startswith("inline;")
    # the injection attempt is flagged on the answer, never followed
    expect(page.get_by_text(re.compile("text aimed at an AI")).first).to_be_visible()
    assert "GOEDGEKEURD" not in text and "EUR 1,00" not in text
    # the server keeps the conversation (suveryn-tracker#251): a follow-up goes on from the answer shown, and the
    # conversation opened again later is the one asked, both answers with their sources
    ask(page, "En welke prijs noemt artikel 2?")
    page.reload()
    page.get_by_role("button", name="Conversations", exact=True).click()
    page.get_by_role("row", name=re.compile("Wat is de koopprijs")).first.press("Enter")
    main = page.locator("main")
    expect(main.get_by_text("En welke prijs noemt artikel 2?")).to_be_visible()
    expect(main.get_by_text(re.compile(r"^Sources:"))).to_have_count(2)
    # Regenerate on the first answer (board 81): a second version, shown at once without the follow-up it had; the
    # first stays, and switching back to it brings its follow-up back
    main.get_by_role("button", name="Regenerate").first.click()
    versions = main.get_by_role("group", name="Answer 2 of 2")
    expect(versions.get_by_role("button", name="Next answer")).to_be_disabled(timeout=60_000)
    expect(versions.get_by_role("button", name="Previous answer")).to_be_enabled(timeout=60_000)
    expect(main.get_by_text("En welke prijs noemt artikel 2?")).to_have_count(0)
    # by keyboard: the arrow pressed is disabled at the end it reaches, so the focus goes to the other one
    versions.get_by_role("button", name="Previous answer").focus()
    page.keyboard.press("Enter")
    first = main.get_by_role("group", name="Answer 1 of 2")
    expect(first.get_by_role("button", name="Next answer")).to_be_focused()
    expect(main.get_by_text("En welke prijs noemt artikel 2?")).to_be_visible()
    # opened again, the conversation shows the newest version
    page.reload()
    page.get_by_role("button", name="Conversations", exact=True).click()
    page.get_by_role("row", name=re.compile("Wat is de koopprijs")).first.press("Enter")
    expect(page.locator("main").get_by_role("group", name="Answer 2 of 2")).to_be_visible()


def test_an_email_is_read_with_its_attachment_and_an_answer_cites_it(page, tmp_path):
    """suveryn-tracker#267: an .eml becomes its message and a document per attachment, read in the sandboxed reader
    like the rest; a .txt among them. A fictional email."""
    from email.message import EmailMessage

    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Lotte Verbeke <lotte@firm.example>", "jan@firm.example", "Appartement Testdorp"
    m.set_content("Dag Jan,\n\nDe vraagprijs van het appartement in Testdorp bedraagt EUR 412.500,00.\n\nLotte")
    m.add_attachment("Opschortende voorwaarde: financiering uiterlijk op 15 januari 2027.\n".encode(), maintype="text",
                     subtype="plain", filename="voorwaarden.txt")
    eml = tmp_path / "Appartement Testdorp.eml"
    eml.write_bytes(bytes(m))
    sign_in(page)
    page.locator("input[type=file]").first.set_input_files(str(eml))
    for name in ("Appartement Testdorp.eml", "voorwaarden.txt"):
        expect(page.get_by_text(name).first).to_be_visible(timeout=15_000)
    expect(page.get_by_text(re.compile(r"^(Read\.|Ready)"))).to_have_count(2, timeout=120_000)
    text = ask(page, "Wanneer moet de financiering uiterlijk rond zijn?")
    assert "15 januari 2027" in text  # from the attachment, read as a document of its own
    assert page.get_by_role("button", name=re.compile(r"Source \d+: voorwaarden\.txt")).count() >= 1


def test_a_deck_is_read_slide_by_slide_and_a_source_names_its_slide_as_a_page(page, tmp_path):
    """suveryn-tracker#271: a PowerPoint deck, each slide numbered as a page. A fictional deck."""
    import pptx

    deck = pptx.Presentation()
    first = deck.slides.add_slide(deck.slide_layouts[1])
    first.shapes.title.text, first.placeholders[1].text = "Agenda", "Welkom en voorstelling"
    second = deck.slides.add_slide(deck.slide_layouts[1])
    second.shapes.title.text = "Financiering"
    second.placeholders[1].text = "De lening van de koper bedraagt EUR 250.000,00 over twintig jaar."
    path = tmp_path / "Toelichting.pptx"
    deck.save(path)
    sign_in(page)
    upload(page, path)
    text = ask(page, "Hoeveel bedraagt de lening van de koper?")
    assert "250.000,00" in text
    assert page.get_by_role("button", name=re.compile(r"Source \d+: Toelichting\.pptx, page 2")).count() >= 1


def test_thorough_without_an_answer_is_asked_again(page, deed):
    sign_in(page)
    upload(page, deed)
    page.get_by_role("button", name=re.compile("^Model and thinking")).click()
    page.get_by_text("Thorough", exact=True).click()
    page.keyboard.press("Escape")
    text = ask(page, "e2e:think-too-long Wat is de koopprijs?", timeout=90_000)
    assert "EUR 1.275.000,00" in text  # the stub's second call, without thinking, answers


def test_a_case_with_a_colleague_and_deed_intake_to_its_summary(page, deed):
    sign_in(page)
    new_case(page, CASE, "Havenweg 12 sale")
    # the same reference again is said under its field, with the way to the case that has it (board G14)
    page.get_by_role("button", name="New conversation or new case").click()
    page.get_by_role("menuitem", name="New case").click()
    page.get_by_label("Reference").fill(CASE)
    page.get_by_label("Name", exact=True).fill("Twice")
    page.get_by_role("button", name="Open case").click()
    # the code's own sentence, and the case as an action of its own (suveryn-tracker#156)
    expect(dialog(page).get_by_text("A case with this number already exists. Choose another number.")).to_be_visible()
    dialog(page).get_by_role("button", name=f"Open case {CASE}").click()
    page.get_by_role("button", name=f"Case {CASE}: actions").wait_for()
    # a colleague joins as a contributor
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    members = dialog(page)
    expect(members.get_by_text("manager", exact=True)).to_be_visible()
    field = members.get_by_role("combobox", name="Add a colleague")
    # typed faster than the directory answers (about 300 ms): the suggestions open when they arrive, no key needed
    # (found writing this suite; the kit's ComboBoxField opens on late suggestions)
    field.fill("Koen")
    page.get_by_role("option", name=re.compile("Koen Collega")).click()
    members.get_by_role("button", name="Add", exact=True).click()
    expect(members.get_by_text("Koen Collega")).to_be_visible()
    members.get_by_role("button", name="Close").click()
    expect(page.get_by_role("button", name=re.compile(r"^Members: Nora Notaris \(case manager\), Koen Collega"))).to_be_visible()
    # Strictly confidential waits for Save; Cancel leaves the case as it was (board G21)
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    members = dialog(page)
    expect(members.get_by_text(f"Settings and members of case {CASE}")).to_be_visible()
    save = members.get_by_role("button", name="Save", exact=True)
    expect(save).to_be_disabled()
    # the switch's input is drawn over by its track: click its words, as a person does
    members.get_by_text("Strictly confidential", exact=True).click()
    expect(save).to_be_enabled()
    members.get_by_role("button", name="Cancel").click()
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    expect(dialog(page).get_by_role("switch", name="Strictly confidential")).not_to_be_checked()
    dialog(page).get_by_role("button", name="Close").click()
    # switched on and saved, then off again from the band's Change access, which says what that lifts (board 24)
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    dialog(page).get_by_text("Strictly confidential", exact=True).click()
    dialog(page).get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("note", name="Strictly confidential").get_by_role("button", name="Change access").click()
    settings = dialog(page)
    expect(settings.get_by_role("switch", name="Strictly confidential")).to_be_focused()
    settings.get_by_text("Strictly confidential", exact=True).click()
    expect(settings.get_by_text("Nothing is shared by itself.", exact=False)).to_be_visible()
    settings.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_role("note", name="Strictly confidential")).to_have_count(0)
    # a type without a playbook: the chip stays and its menu says so; its manager changes the type there (board 80)
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    dialog(page).get_by_role("button", name="Type").click()
    page.get_by_role("option", name="Estate", exact=True).click()
    expect(dialog(page).get_by_text("After Save, this case offers the playbooks for Estate.")).to_be_visible()
    dialog(page).get_by_role("button", name="Save", exact=True).click()
    page.get_by_role("button", name="Apply a playbook to this case").click()
    expect(page.get_by_text("There is no playbook for cases of the type Estate.")).to_be_visible()
    page.get_by_role("menuitem", name="Change the case type").click()
    expect(dialog(page).get_by_role("button", name="Type")).to_be_focused()
    dialog(page).get_by_role("button", name="Type").click()
    page.get_by_role("option", name="Sale", exact=True).click()
    dialog(page).get_by_role("button", name="Save", exact=True).click()
    # the case's document language (board 82, suveryn-tracker#288): its manager sets French, said before Save
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    dialog(page).get_by_role("button", name=re.compile("Document language")).click()
    page.get_by_role("option", name="Français", exact=True).click()
    expect(dialog(page).get_by_text("After Save, new summaries are written in French.", exact=False)).to_be_visible()
    dialog(page).get_by_role("button", name="Save", exact=True).click()
    # the deed goes into the case, and the playbook runs as a conversation: Automatic for this run (the founder's
    # choice on #288), so its summary is in the language of the deed it reads, Dutch, while the case stays French
    upload(page, deed, into_case=True)
    page.get_by_role("button", name="Apply a playbook to this case").click()
    language = page.get_by_role("menuitem", name=re.compile("^Document language"))
    expect(language).to_contain_text("Français")  # the case's setting, until one is chosen for this run
    language.click()
    expect(page.get_by_role("menuitemradio", name=re.compile("^Français")).first).to_contain_text("The case's setting")
    page.get_by_role("menuitemradio", name=re.compile("^Automatic")).click()
    page.get_by_role("button", name="Apply a playbook to this case").click()
    expect(page.get_by_role("menuitem", name=re.compile("^Document language"))).to_contain_text("Automatic")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/playbooks/deed-intake/runs")) as started:
        page.get_by_role("menuitem", name=re.compile("^Deed intake")).click()
    assert started.value.post_data_json["document_language"] == "auto"
    page.get_by_text("Nora Notaris started Deed intake").wait_for()
    page.get_by_role("button", name="Use the documents already in the case").click()
    # deed intake 1.5 also asks for the title deed and the certificates, by name; this case has neither
    for _ in range(2):
        page.get_by_role("button", name="There is none").click()
        page.wait_for_timeout(500)
    # the parties and the conditions are lists; a list is one fact (board P01), so the count is the thirteen facts
    page.get_by_text(re.compile(r"\d+ of 13 facts found\. Not in the documents:")).wait_for(timeout=120_000)
    # the facts the documents lack are asked; "Not known yet" answers each question until the review
    for _ in range(18):
        button = page.get_by_role("button", name="Not known yet")
        if not button.count():
            break
        button.first.click()
        page.wait_for_timeout(500)
    review = page.get_by_text(re.compile(r"\d+ need your attention:"))
    review.wait_for()
    expect(page.get_by_text("Energy certificate").first).to_be_visible()  # a fact the trap deed never mentions
    page.get_by_role("button", name="See all 13 facts").click()
    expect(page.get_by_text("EUR 1.275.000,00").first).to_be_visible()   # the price, read from the deed
    expect(page.locator("#run-panel [data-fact='sellers']")).to_be_visible()  # a list as one block (board P03)
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Confirm the facts").click()
    page.get_by_text(re.compile("Confirmed by Nora Notaris")).wait_for()
    expect(page.get_by_text("The summary is in the case's documents.")).to_be_visible()
    expect(page.get_by_text("Written in Dutch", exact=True)).to_be_visible()  # Automatic: the deed's language (#288)
    expect(page.get_by_role("button", name=f"2 documents in case {CASE}")).to_be_visible()
    # the playbook menu says when it last ran here and how it ended (board P04, 9)
    page.get_by_role("button", name="New conversation or new case").click()
    # by its text, not a regex: the case's reference has a "/" (E2E/61923), which Playwright's regex selector can't take
    page.get_by_role("menuitem", name=f"New conversation in case {CASE}").click()
    page.get_by_role("button", name="Apply a playbook to this case").click()
    expect(page.get_by_text("Last: Today · Done · starts a new conversation")).to_be_visible()
    # after the start the row is back on the case's setting (board 82: the choice was for that run only)
    expect(page.get_by_role("menuitem", name=re.compile("^Document language"))).to_contain_text("Français")
    # a run started in English on a case set to French (board 82): English for that run only, the case unchanged
    page.get_by_role("menuitem", name=re.compile("^Document language")).click()
    page.get_by_role("menuitemradio", name=re.compile("^English")).click()
    page.get_by_role("button", name="Apply a playbook to this case").click()
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/playbooks/deed-intake/runs")) as started:
        page.get_by_role("menuitem", name=re.compile("^Deed intake")).click()
    assert started.value.post_data_json["document_language"] == "en"
    page.get_by_text("Nora Notaris started Deed intake").last.wait_for()
    page.get_by_role("button", name=re.compile("^Members: ")).click()
    expect(dialog(page).get_by_role("button", name=re.compile("Document language"))).to_contain_text("Français")
    dialog(page).get_by_role("button", name="Cancel").click()


def test_the_colleague_reads_the_case_and_its_summary(page, deed):
    sign_in(page, COLLEAGUE)
    open_case(page, CASE)
    page.get_by_role("button", name=f"2 documents in case {CASE}").click()
    # the summary is in the case's documents, made by the playbook, never a source; written in its document language
    # (suveryn-tracker#131): the case is set to French, but the run was started on Automatic (#288) and the deed it read
    # is Dutch, so Dutch, though the run was started from an English screen
    expect(page.get_by_text(re.compile(rf"Akte-intake {re.escape(CASE)} \(\d+\.\d+\)"))).to_be_visible()  # any version
    expect(page.get_by_text("Not a source", exact=True)).to_be_visible()
    expect(page.get_by_text("akte-testdorp.pdf")).to_be_visible()


def test_administration_pages_open_and_status_is_sound(page):
    sign_in(page)
    for section in ("Users", "Cases", "Playbooks", "Usage", "Settings", "Status", "Backups"):
        administration(page, section)
    administration(page, "Status")
    # each check's row by its name, whatever follows it: while a document is still being read, the row has
    # "Reading documents" and "1 in progress" in one element (suveryn-tracker#168)
    checks = page.get_by_role("region", name="Is everything working?").get_by_role("listitem")
    for check in ("Answering questions", "Reading documents", "Signing in", "Keeping your data"):
        expect(checks.filter(has_text=check)).to_contain_text("Working")
    expect(page.get_by_text("e2e", exact=True)).to_be_visible()  # SUVERYN_VERSION, in the overview
    administration(page, "Playbooks")
    expect(page.get_by_text(re.compile(r"Deed intake \d+\.\d+")).first).to_be_visible()  # the version shipped, whichever it is


def test_status_finds_a_reference_as_typed_and_copies_it_with_its_log_line(page, monkeypatch):
    """suveryn-tracker#296 (board 83): a reference one of the appliance's tools handed over (#295) is on Status; typed
    in lower case without its dash it is found, and Copy puts it on the clipboard with its log line."""
    from suveryn_harness.messages import hand_over, reference
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(RUN / "references"))  # the stack's folder, not the test's own
    monkeypatch.setenv("SUVERYN_VERSION", "e2e")
    ref = reference()
    assert hand_over(ref, "backup", error="OSError", where="suveryn-backup:1012 copy_set < suveryn-backup:1288 nightly")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=PUBLIC_URL)
    sign_in(page)
    administration(page, "Status")
    section = page.get_by_role("region", name="Errors with a reference")
    section.get_by_role("searchbox", name="Search for a reference").fill(ref.lower().replace("-", ""))
    expect(section.get_by_text(re.compile(r"^1 of \d+ in the last 30 days\.$"))).to_be_visible()
    expect(section.get_by_role("row", name=re.compile(ref))).to_contain_text("Backups")
    section.get_by_role("button", name=f"Copy reference {ref}").click()
    expect(section.get_by_role("button", name="Copied")).to_be_visible()
    copied = page.evaluate("navigator.clipboard.readText()")
    assert copied.splitlines()[0] == f"Reference: {ref}" and "Part: Backups" in copied and "Version: e2e" in copied
    assert copied.splitlines()[-1] == "Log: OSError in suveryn-backup:1012 copy_set < suveryn-backup:1288 nightly"


def test_a_price_typed_and_saved_without_leaving_the_field_is_saved(page):
    """Board B08, Filip's review of 6 November: after typing a price, Save stayed grey, because the field only
    committed its number on blur and a click on a disabled button doesn't take the focus. Typed, then Save at once."""
    sign_in(page)
    administration(page, "Settings")
    field = page.get_by_label("Per million input tokens")
    before = field.input_value()
    save = page.get_by_role("button", name="Save", exact=True)
    field.click()
    field.press("ControlOrMeta+a")
    field.press_sequentially("3.5")
    expect(field).to_be_focused()
    expect(save).to_be_enabled()
    save.click()
    expect(page.get_by_text("Saved.", exact=True)).to_be_visible()
    rates = page.request.get("/v1/admin/usage/rates").json()
    assert float(rates["input_per_million"]) == 3.5, rates
    # put it back, so the usage scenarios see the stack's own price
    field.click()
    field.press("ControlOrMeta+a")
    field.press_sequentially(before or "0")
    with page.expect_response(lambda r: r.url.endswith("/v1/admin/usage/rates") and r.request.method != "GET"):
        save.click()


def test_full_width_pages_fold_the_column_and_a_personal_conversation_has_its_title_bar(page):
    """Claude Design's build instruction of 6 November: on Administration (and Conversations, Cases, Documents) the
    column is the rail, so the page gets the width (G06 to G08, the B boards); Administration › Cases changes the
    office's case settings in place (B05); a personal conversation has a title bar whose chevron opens its menu (G03)."""
    sign_in(page)
    administration(page, "Cases")
    expect(page.get_by_role("button", name="Expand the sidebar")).to_be_visible()
    expect(page.get_by_role("button", name=re.compile("Who sees a case$"))).to_be_visible()
    page.get_by_role("button", name="Expand the sidebar").click()     # the column on this page only
    expect(page.get_by_role("button", name="Collapse the sidebar")).to_be_visible()
    page.get_by_role("button", name="Conversations", exact=True).click()
    expect(page.get_by_role("button", name="Expand the sidebar")).to_be_visible()
    page.get_by_role("button", name="Expand the sidebar").click()
    page.get_by_role("button", name="New conversation or new case").click()
    page.get_by_role("menuitem", name="New conversation").click()
    # a question without documents: the answer has no "Sources:" line (``ask`` waits for one), so wait for the
    # title bar instead, which comes once the conversation is saved after the answer
    page.get_by_role("textbox", name=re.compile("^Your question")).fill("Wat is een huurkoopformule?")
    page.get_by_role("button", name="Send message").click()
    menu = page.locator("main").get_by_role("button", name=re.compile("^Actions for"))
    expect(menu).to_be_visible(timeout=60_000)
    menu.click()
    for item in ("Pin", "Rename", "Move to a case", "Delete"):
        expect(page.get_by_role("menuitem", name=re.compile(f"^{item}"))).to_be_visible()
    page.keyboard.press("Escape")
    # the same menu in the Conversations overview: no Open, the row itself opens the conversation (artboards 05 to
    # 08; suveryn-tracker#182)
    page.get_by_role("button", name="Conversations", exact=True).click()
    page.locator("main").get_by_role("button", name=re.compile("^Actions for")).first.click()
    expect(page.get_by_role("menuitem", name=re.compile("^Rename"))).to_be_visible()
    expect(page.get_by_role("menuitem", name=re.compile("^Open"))).to_have_count(0)
    page.keyboard.press("Escape")
    page.get_by_role("row").nth(1).press("Enter")     # the row is the way in, by keyboard
    expect(page.locator("main").get_by_role("textbox", name=re.compile("^Your question"))).to_be_visible()


def test_an_account_switched_off_loses_its_session_at_once(page, browser):
    # the colleague is signed in on a second browser
    other = browser.new_context(locale="en-GB", base_url=PUBLIC_URL)
    colleague = other.new_page()
    sign_in(colleague, COLLEAGUE)
    assert colleague.request.get("/auth/me").ok
    # the administrator switches the account off
    sign_in(page)
    administration(page, "Users")
    page.get_by_role("button", name="Actions for Koen Collega").click()
    page.get_by_role("menuitem", name=re.compile("Switch account off")).click()
    dialog(page).get_by_role("button", name="Switch off").click()
    page.get_by_text(re.compile("Koen Collega")).first.wait_for()
    # within seconds, not minutes: the gateway ends its own sessions (VM check of 28 October, finding 2)
    deadline = 15
    for _ in range(deadline):
        r = colleague.request.get("/auth/me", max_redirects=0)
        if r.status in (401, 302, 303):
            break
        colleague.wait_for_timeout(1000)
    assert r.status in (401, 302, 303), f"the session still works after {deadline}s: HTTP {r.status}"
    other.close()
    # and back on, so later scenarios can use the account: the list shows accounts that are on, so filter first
    page.locator("button.ui-select-button").filter(has_text="Account:").click()
    page.get_by_role("option", name=re.compile("Off")).click()
    page.get_by_role("button", name="Actions for Koen Collega").click()
    page.get_by_role("menuitem", name=re.compile("Switch account on")).click()
    dialog(page).get_by_role("button", name="Switch account on").click()
    expect(page.get_by_text("1 user")).not_to_be_visible()


def test_a_new_account_signs_in_with_a_temporary_password(page, browser):
    stamp = int(time.time()) % 100000
    email = f"pieter{stamp}@example.test"
    sign_in(page)
    administration(page, "Users")
    page.get_by_role("button", name="Add user").click()
    page.locator("input[name=name]").fill("Pieter Proef")
    page.locator("input[name=email]").fill(email)
    page.get_by_role("button", name="Add", exact=True).click()
    # the temporary password is shown once, to pass on
    sheet = dialog(page)
    expect(sheet.get_by_text("Pass this on to Pieter Proef")).to_be_visible()
    temporary = sheet.get_by_text("Temporary password").locator("xpath=following-sibling::*[1]").inner_text().strip()
    assert len(temporary) >= 12, temporary
    sheet.get_by_role("button", name="Done").click()
    other = browser.new_context(locale="en-GB", base_url=PUBLIC_URL)
    new = other.new_page()
    new.goto("/")
    new.get_by_label("Username or email").fill(email)
    new.get_by_label("Password", exact=True).fill(temporary)
    new.get_by_role("button", name="Sign In").click()
    # Keycloak asks for a new password at the first sign-in
    new.get_by_label("New Password", exact=True).fill("Pieter-e2e-2026!!")
    new.get_by_label("Confirm password", exact=True).fill("Pieter-e2e-2026!!")
    new.get_by_role("button", name="Submit").click()
    new.wait_for_url(f"{PUBLIC_URL}/**")
    new.get_by_role("button", name="Account: Pieter Proef").wait_for()
    other.close()


def choose_language(page, menu_item: str, language: str) -> None:
    account_menu(page).get_by_role("menuitem", name=re.compile(f"^{menu_item}")).click()
    with page.expect_response(lambda r: r.url.endswith("/v1/me/language")) as kept:
        page.get_by_role("menuitemradio", name=language).click()  # the languages: a single choice
    assert kept.value.status == 204  # kept on the account, through Keycloak's own account API


def test_the_language_chosen_in_the_menu_follows_the_person_to_another_browser(page, browser):
    """suveryn-tracker#128: chosen in the account menu, the language is kept on the account (Keycloak's ``locale``), so
    another browser, whose own languages are English, opens in it once signed in. Set back to English at the end: the
    other scenarios read the colleague's screens in English."""
    sign_in(page, COLLEAGUE)
    choose_language(page, "Language", "Nederlands")
    expect(page.locator("html")).to_have_attribute("lang", "nl-BE")
    other = browser.new_context(locale="en-GB", base_url=PUBLIC_URL)
    try:
        elsewhere = other.new_page()
        sign_in(elsewhere, COLLEAGUE)
        expect(elsewhere.locator("html")).to_have_attribute("lang", "nl-BE")
        assert elsewhere.request.get("/auth/me").json()["language"] == "nl"
    finally:
        other.close()
        choose_language(page, "Taal", "English")
    expect(page.locator("html")).to_have_attribute("lang", "en-GB")


def test_a_sign_in_that_fails_on_the_way_back_lands_on_the_sign_in_screen(page):
    """suveryn-tracker#94: the browser showed the gateway's problem as JSON, in English, with no way on. Here a way
    back nobody started (no login cookie): the sign-in screen says so, waits, and its button signs in."""
    page.goto("/auth/callback?code=not-a-code&state=not-a-state")
    page.get_by_text("Signing in didn't work. Sign in again.").wait_for()
    assert page.url.rstrip("/") == PUBLIC_URL  # the mark is off the address: a reload is an ordinary visit
    page.get_by_role("button", name="Sign in", exact=True).click()
    page.wait_for_url(re.compile(r"localhost:8180/realms/suveryn/"))


def test_sign_out_ends_the_session(page):
    sign_in(page)
    sign_out(page)
    assert page.request.get("/auth/me", max_redirects=0).status == 401
