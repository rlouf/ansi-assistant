"""Desktop, mobile and portable HTML checks with Chromium."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright
from test_server import ROOT, available_port, launch


class BrowserTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        engine = sync_playwright().start()
        cls.addClassCleanup(engine.stop)
        cls.browser = engine.chromium.launch(
            executable_path=os.getenv("CHROMIUM") or shutil.which("chromium")
        )
        cls.addClassCleanup(cls.browser.close)

    def visit(self, width):
        self.page = self.browser.new_page(viewport={"width": width, "height": 900})
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(6000)
        self.errors = []
        self.requests = []
        self.page.on("pageerror", lambda error, log=self.errors: log.append(str(error)))
        self.page.on(
            "request", lambda request, log=self.requests: log.append(request.url)
        )

    def click(self, name):
        self.page.get_by_role("button", name=name, exact=True).click()

    def fits(self):
        self.assertTrue(
            self.page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
        )
        self.assertFalse(self.errors)

    def unlock(self):
        self.page.locator("#unlock input").fill(
            json.loads((self.data / "service.json").read_text())["code"]
        )
        self.page.keyboard.press("Enter")

    def test_external_files(self):
        with tempfile.TemporaryDirectory() as temp:
            self.data = Path(temp)
            port = available_port()
            self.visit(1100)
            launch(temp, "start", "--port", port)
            try:
                p = self.page
                p.goto(f"http://127.0.0.1:{port}/")
                self.unlock()
                p.get_by_role("button", name="Continue", exact=True).wait_for()
                file = self.data / ".ansi/agents/writer.md"
                file.parent.mkdir(parents=True)
                file.write_text("---\nname: Writer\n---\nDraft a newsletter.")
                p.get_by_text("Draft a newsletter.", exact=True).first.wait_for()
                file.write_text("invalid")
                p.locator("#fileStatus:visible").wait_for()
                file.write_text("---\nname: Writer\n---\nReview a newsletter.")
                p.get_by_text("Review a newsletter.", exact=True).first.wait_for()
                file.unlink()
                p.get_by_role("button", name="Continue", exact=True).wait_for()
                self.fits()
            finally:
                launch(temp, "stop")

    def test_setup_restart(self):
        for width in (1350, 390):
            with self.subTest(width=width), tempfile.TemporaryDirectory() as temp:
                self.data = Path(temp)
                port = available_port()
                origin = f"http://127.0.0.1:{port}/"
                self.visit(width)
                launch(temp, "start", "--port", port)
                try:
                    p = self.page
                    p.goto(origin)
                    self.unlock()
                    self.click("Continue")
                    self.click("Continue")
                    self.click("Review setup")
                    self.click("Add another agent")
                    self.click("Create your own agent")
                    p.fill("[name=name]", "Morning brief")
                    with p.expect_response(
                        lambda r: (
                            r.url.endswith("/api/draft")
                            and "Review priorities." in (r.request.post_data or "")
                        )
                    ):
                        p.fill(
                            "[name=instructions]",
                            "Review priorities. <script>alert('example')</script>",
                        )
                    p.reload()
                    p.wait_for_selector("[name=name]")
                    self.assertIn(
                        "Review priorities.", p.input_value("[name=instructions]")
                    )
                    self.click("Continue")
                    self.assertIn("different name", p.inner_text("#toast"))
                    p.fill("[name=name]", "Morning brief!")
                    self.fits()
                    self.click("Continue")
                    p.select_option("[name=schedule]", "weekdays")
                    p.fill("[name=time]", "08:00")
                    self.assertIn("catchup: latest", p.inner_text(".code"))
                    self.click("Review setup")
                    self.click("Edit Morning brief!")
                    self.click("Continue")
                    self.click("Review setup")
                    self.click("Open workspace")
                    p.wait_for_selector("#composer")
                    self.fits()
                    self.click("What can you do?")
                    p.locator("#messages").get_by_text(
                        "Review priorities.", exact=False
                    ).wait_for()
                    self.click("Agent file")
                    file = self.data / ".ansi/agents/morning-brief-2.md"
                    self.assertEqual(p.text_content("#pane pre"), file.read_text())
                    self.assertTrue((file.parent / "morning-brief.md").is_file())
                    self.click("Notes")
                    p.fill("#notesText", "Private")
                    self.click("Save notes")
                    p.get_by_text("Notes saved.", exact=True).wait_for()
                    self.assertNotIn("Private", file.read_text())
                    launch(temp, "restart")
                    p.reload()
                    self.unlock()
                    p.wait_for_selector("#composer")
                    self.assertEqual(
                        p.locator("[data-cmd=pick][aria-pressed=true]").get_attribute(
                            "data-id"
                        ),
                        "morning-brief-2",
                    )
                    self.assertEqual(p.locator("[data-cmd=pick]").count(), 2)
                    self.assertIn("Review priorities.", p.inner_text("#messages"))
                    self.fits()
                    if os.getenv("CAPTURE"):
                        p.screenshot(path=f"/tmp/assistant-{width}.png", full_page=True)
                    self.assertTrue(
                        all(url.startswith(origin) for url in self.requests),
                        [url for url in self.requests if not url.startswith(origin)],
                    )
                finally:
                    launch(temp, "stop")

    def test_offline_export(self):
        self.visit(390)
        html = (ROOT / "dist/ansi-assistant.html").read_text()
        self.page.set_content(html)
        self.click("Continue")
        self.click("Continue")
        self.click("Review setup")
        self.click("Open workspace")
        self.click("What should I focus on today?")
        self.click("Make this a routine")
        self.click("Continue")
        self.assertEqual(self.page.input_value("[name=schedule]"), "weekdays")
        self.click("Save changes")
        self.assertIn("catchup: latest", self.page.inner_text("#pane pre"))
        self.fits()
        self.assertEqual(self.requests, [])


if __name__ == "__main__":
    unittest.main()
