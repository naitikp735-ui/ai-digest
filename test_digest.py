import datetime as dt
import unittest

import digest as d

NOW = dt.datetime(2026, 12, 25, 12, 0, tzinfo=dt.timezone.utc)

RSS = b"""<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel><item>
<title>OpenAI ships &amp; tests model</title><link>https://example.com/a?utm_source=x</link>
<pubDate>Fri, 25 Dec 2026 09:00:00 GMT</pubDate><description>&lt;p&gt;Hello &lt;b&gt;world&lt;/b&gt;&lt;/p&gt;</description></item></channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry>
<title>Atom item</title><link rel="self" href="https://example.com/self"/><link rel="alternate" href="https://example.com/atom-item"/>
<published>2026-12-24T12:00:00Z</published><summary>short summary</summary></entry></feed>"""


class ParseTest(unittest.TestCase):
    def test_rss(self):
        [e] = d.parse_feed(RSS)
        self.assertEqual(e["title"], "OpenAI ships & tests model")
        self.assertEqual(e["link"], "https://example.com/a?utm_source=x")
        self.assertEqual(e["ts"], dt.datetime(2026, 12, 25, 9, 0, tzinfo=dt.timezone.utc))
        self.assertEqual(e["summary"], "Hello world")

    def test_atom(self):
        [e] = d.parse_feed(ATOM)
        self.assertEqual(e["link"], "https://example.com/atom-item")
        self.assertEqual(e["ts"], dt.datetime(2026, 12, 24, 12, 0, tzinfo=dt.timezone.utc))


class PipelineTest(unittest.TestCase):
    def item(self, **kw):
        base = dict(section="research", source="OpenAI", group="OpenAI", title="t",
                    link="https://x/1", summary="", ts=NOW, score=1.0)
        base.update(kw)
        return base

    def test_dedupe_keeps_higher_score(self):
        a = self.item(link="https://www.x.com/p/", title="Same title!", score=1)
        b = self.item(link="https://x.com/p?utm=1", title="other", score=5)
        c = self.item(link="https://y.com/z", title="same   TITLE", score=3)
        out = d.dedupe([a, b, c])
        self.assertEqual([x["score"] for x in out], [5.0, 3.0])  # both dupes of "same title" dropped

    def test_clean_text_strips_html(self):
        self.assertEqual(d.clean_text("<p>A &amp; <b>B</b></p>"), "A & B")

    def test_select_limits_and_source_cap(self):
        arx = [self.item(group="arXiv", title=f"p{i}", link=f"https://arxiv.org/{i}", score=10 - i)
               for i in range(6)]
        oai = [self.item(group="OpenAI", title=f"o{i}", link=f"https://openai.com/{i}", score=5 - i)
               for i in range(3)]
        picked = d.select(arx + oai)
        self.assertEqual(len(picked), 5)
        self.assertEqual(sum(1 for x in picked if x["group"] == "arXiv"), 3)

    def test_clean_summary(self):
        good = d.clean_summary({"what_happened": ["a"], "why_it_matters": ["b"],
                                "section_leads": {"research": "x", "bogus": "y"}, "hiring_signal": "s"})
        self.assertEqual(good["section_leads"], {"research": "x"})
        with self.assertRaises(ValueError):
            d.clean_summary({"what_happened": []})
        with self.assertRaises(ValueError):
            d.clean_summary(["not", "a", "dict"])

    def test_compose_fallback(self):
        items = [self.item(section="industry", source="TechCrunch AI", title="Big funding",
                           link="https://t/1", score=4.0)]
        md = d.compose(items, None, NOW)
        self.assertIn("## Top 5 today", md)
        self.assertIn("## Industry & Funding", md)
        self.assertIn("[Big funding](https://t/1)", md)

    def test_compose_llm(self):
        items = [self.item(section="jobs", source="Hacker News", title="Who is hiring",
                           link="https://n/1", score=4.0)]
        summary = {"what_happened": ["W"], "why_it_matters": ["Y"],
                   "section_leads": {"jobs": "L"}, "hiring_signal": "H"}
        md = d.compose(items, summary, NOW)
        self.assertIn("## What happened", md)
        self.assertIn("**Hiring signal:** H", md)
        self.assertIn("*L*", md)
        self.assertNotIn("Top 5 today", md)


if __name__ == "__main__":
    unittest.main()
