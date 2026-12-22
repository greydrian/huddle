"""The phone upload page in a phone-sized browser: pair with a code from
Admin, build up a two-page letter one photo at a time, and send it."""

import io

import pytest
from PIL import Image
from playwright.async_api import expect
from test_touch_targets import _too_small

pytestmark = pytest.mark.e2e

PHONE = {"width": 390, "height": 844}


def _photo(name, colour):
    out = io.BytesIO()
    Image.new("RGB", (60, 80), colour).save(out, format="JPEG")
    return {"name": name, "mimeType": "image/jpeg", "buffer": out.getvalue()}


async def _pair(page, server):
    """Makes a code in Admin, then opens what its QR code holds. (Admin shows
    no QR code on 127.0.0.1, so the code is read with the app's own key.)"""
    await page.goto(f"{server.url}/admin/login")
    await page.fill("input[name=pin]", "1234")
    await page.click("button[type=submit]")
    await page.goto(f"{server.url}/admin?tab=school")
    await page.click("text=Pair a phone")
    await page.wait_for_selector("text=Make a new code")
    await page.goto(f"{server.url}/phone/pair?code={server.pairing_code()}")
    await page.fill("input[name=name]", "Mum's phone")
    await page.click("button:has-text('Pair this phone')")
    await page.wait_for_selector("text=Send a school letter")


async def test_pair_and_send_a_two_page_letter(start_server, page):
    server = start_server()
    await page.set_viewport_size(PHONE)
    await _pair(page, server)
    assert await _too_small(page) == []
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    # Nothing picked: refused on the page, nothing sent.
    await page.click("#phone-send")
    await expect(page.locator("#phone-error")).to_have_text("Take a photo or choose a file first.")

    # The camera gives one photo at a time; they add up, and one can be taken out.
    await page.set_input_files("#phone-camera", _photo("one.jpg", "red"))
    await page.set_input_files("#phone-camera", _photo("two.jpg", "blue"))
    await page.set_input_files("#phone-files", [_photo("three.jpg", "green"), _photo("four.jpg", "white")])
    await expect(page.locator("#phone-list li")).to_have_count(4)
    await expect(page.locator("#phone-error")).to_contain_text("at most 3 files")
    assert await _too_small(page) == []
    await page.click("[aria-label='Remove three.jpg']")
    await page.click("[aria-label='Remove four.jpg']")
    await expect(page.locator("#phone-error")).to_be_hidden()

    await page.click("#phone-send")
    await page.wait_for_selector("text=Sent.")
    rows = server.query("SELECT kind, subject, attachment_count, sent_from FROM import_sources")
    assert rows == [("upload", "one.jpg, two.jpg", 2, "Mum's phone")]
