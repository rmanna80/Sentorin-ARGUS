"""Browser checks for keyboard answers, the signal summary, and shared-computer sign-in."""
import pytest
from test_browser import TOKEN, answer_until, browser, download, page, service, state, wait_js  # noqa: F401

pytestmark = pytest.mark.browser
TINY = {"schema": "argus.template", "version": 1, "id": "tiny", "name": "Tiny", "steps": [
    {"id": "quiet", "type": "quiet_baseline", "name": "Quiet baseline", "prompt": "Rest quietly", "duration_s": 6.0},
    {"id": "recovery", "type": "recovery", "name": "Recovery", "prompt": "Return to rest", "duration_s": 3.0}]}
MANAGER, MANAGER_PW = "Lead operator", "correct horse battery"       # test-only values for a local test instance


def test_number_keys_answer_and_review_explains_what_is_missing(page, service):
    page.select_option("#demo-template", "e2e-short")
    page.click("#start-demo")
    page.wait_for_selector("#choices button", timeout=30000)
    first = page.locator("#choices button").first.inner_text()
    page.locator("#task").click()                                   # focus is on the page, not in a text box
    page.keyboard.press("1")
    wait_js(page, "document.querySelector('#guide')?.textContent.includes('Answer recorded')")
    page.keyboard.press("Tab")
    assert page.evaluate("['BUTTON', 'INPUT', 'SELECT', 'A'].includes(document.activeElement.tagName)")
    page.focus("#note")
    page.keyboard.type("2 is typed into the note, not taken as an answer")
    answer_until(page, "#timeline")
    doc = service.call("/api/document")
    assert doc["task_results"][0]["answer"] == first and doc["task_results"][0]["latency_s"] > 0
    box = page.locator("#signal-summary").inner_text()
    assert "Some comparisons are unavailable" in box and "Pulse + motion" in box and "longer prompts" in box
    assert doc["signal_summary"]["channels"]["camera"]["status"] == "ok"


def test_shared_computer_sign_in_gates_history_export_and_delete(page, service):
    service.call("/api/templates", TINY)
    page.reload()
    page.wait_for_selector("#start-demo")
    page.select_option("#demo-template", "tiny")
    page.click("#start-demo")
    answer_until(page, "#timeline", timeout=40)
    page.click("#save-history")
    page.wait_for_selector(".pill.ok:has-text('Saved')")
    page.click("#discard")
    page.get_by_role("button", name="History & settings").click()
    page.wait_for_selector("#accounts")
    assert page.locator("#acc-enable").is_disabled()
    page.fill("#acc-name", MANAGER)
    page.fill("#acc-pass", MANAGER_PW)
    page.fill("#acc-again", MANAGER_PW + "x")
    assert page.locator("#acc-enable").is_disabled(), "mismatched passphrases cannot be submitted"
    page.fill("#acc-again", MANAGER_PW)
    assert page.get_attribute("#acc-pass", "type") == "password"
    page.click("#acc-enable")
    page.wait_for_selector(f"#accounts .pill.ok:has-text('signed in as {MANAGER}')")
    page.wait_for_selector("#acc-users")
    page.fill("#acc-new-name", "Viewer")
    page.fill("#acc-new-pass", "viewer passphrase")
    page.click("#acc-add")
    page.wait_for_selector("#acc-users td:has-text('Viewer')")
    assert "account passphrase" in page.locator("#h-hist").locator("xpath=..").inner_text()
    page.click("#acc-logout")
    page.wait_for_selector("#history-off")
    assert "Sign in to open saved history" in page.locator("#history-off").inner_text() and page.locator("#history-table").count() == 0
    assert service.call("/api/history")["error"]["code"] == "sign_in_required"
    assert b"Tiny" not in (service.data / "history.db").read_bytes() and MANAGER_PW.encode() not in (service.data / "accounts.json").read_bytes()
    page.fill("#acc-name", "Viewer")
    page.fill("#acc-pass", "not the passphrase")
    page.click("#acc-login")
    page.wait_for_selector(".toast.error:has-text('do not match')")
    page.fill("#acc-pass", "viewer passphrase")
    page.click("#acc-login")
    page.wait_for_selector("#history-table")
    page.check("#show-sim")
    page.wait_for_selector("#history-table .pill.sim")
    assert page.locator("#acc-users").count() == 0, "a viewer does not see or manage other people"
    page.locator("#history-table button", has_text="Delete").click()
    page.wait_for_selector(".toast.error:has-text('delete')")
    page.locator("#history-table button", has_text="Open").click()
    page.wait_for_selector("#timeline")
    page.click("#export-pdf")
    page.wait_for_selector(".toast.error:has-text('export')")
    page.click("#discard")
    page.get_by_role("button", name="History & settings").click()
    page.click("#acc-logout")
    page.wait_for_selector("#acc-login")
    page.fill("#acc-name", MANAGER)
    page.fill("#acc-pass", MANAGER_PW)
    page.click("#acc-login")
    page.wait_for_selector("#acc-disable")
    page.fill("#acc-off-pass", MANAGER_PW)
    page.click("#acc-disable")
    page.wait_for_selector("#accounts .pill.off")
    st = service.call("/api/state")["service"]
    assert st["accounts"]["enabled"] is False and st["storage"]["available"] and not st["storage"]["passphrase_protected"]
    assert len(service.call("/api/history?simulated=true")["sessions"]) == 1, "the saved session survives turning sign-in off"
