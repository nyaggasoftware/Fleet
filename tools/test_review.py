import contextlib
import io
import unittest
from urllib.error import HTTPError
import review


class Review(unittest.TestCase):
    def setUp(self):
        self.env = dict(GITHUB_REPOSITORY="me/Fleet", PR_NUMBER="4", GITHUB_REF="refs/heads/main",
                        GH_TOKEN="github", GEMINI_API_KEY="gem", DEEPSEEK_API_KEY="deep")
        self.pr = dict(state="open", base=dict(ref="main"), changed_files=1,
                       head=dict(sha="a", repo=dict(full_name="me/Fleet")))
        self.files = [dict(filename="app.py", patch="+pass", additions=1, deletions=0)]
        self.posts = []
        self.requests = []

    def api(self, url, key, data=None):
        if key == "github":
            if data:
                self.posts.append(data)
            return self.files if "/files?" in url else self.pr
        self.requests.append(key)
        return {"choices": [{"finish_reason": "stop", "message": {"content": "@someone test"}}]}

    def test_review(self):
        review.run(self.env, self.api)
        self.assertEqual(self.requests, ["gem", "deep"])
        self.assertEqual(self.posts[0]["event"], "COMMENT")
        self.assertEqual(self.posts[0]["commit_id"], "a")
        self.assertNotIn("@someone", self.posts[0]["body"])

    def test_missing_key(self):
        del self.env["GEMINI_API_KEY"]
        with self.assertRaises(SystemExit):
            review.run(self.env, self.api)
        self.assertEqual(self.requests, ["deep"])

    def test_truncated_reply_is_named(self):
        def cut(url, key, data=None):
            reply = self.api(url, key, data)
            if key == "deep":
                reply["choices"][0]["finish_reason"] = "length"
            return reply
        with self.assertRaisesRegex(SystemExit, "DeepSeek failed.*finish_reason=length"):
            review.run(self.env, cut)
        self.assertIn("### Gemini", self.posts[0]["body"])

    def test_quota_reason_goes_to_the_log_only(self):
        def limited(url, key, data=None):
            if key == "gem":
                raise HTTPError(url, 429, "", {}, io.BytesIO(b"limit: 0"))
            return self.api(url, key, data)
        with contextlib.redirect_stdout(io.StringIO()) as log, self.assertRaisesRegex(SystemExit, "Gemini failed: 429"):
            review.run(self.env, limited)
        self.assertIn("limit: 0", log.getvalue())
        self.assertNotIn("limit: 0", self.posts[0]["body"])

    def test_stale(self):
        def moved(url, key, data=None):
            if key == "deep":
                self.pr["head"]["sha"] = "b"
            return self.api(url, key, data)
        with self.assertRaises(ValueError):
            review.run(self.env, moved)
        self.assertFalse(self.posts)

    def test_fork(self):
        self.pr["head"]["repo"]["full_name"] = "other/Fleet"
        with self.assertRaises(ValueError):
            review.run(self.env, self.api)
        self.assertFalse(self.requests)

    def test_incomplete(self):
        self.files[0]["additions"] = 4
        with self.assertRaises(ValueError):
            review.run(self.env, self.api)
        self.assertFalse(self.requests)

    def test_size(self):
        self.files[0]["patch"] = "+" + "x"*60001
        with self.assertRaises(ValueError):
            review.run(self.env, self.api)
        self.assertFalse(self.requests)

    def test_non_main(self):
        self.env["GITHUB_REF"] = "refs/heads/topic"
        with self.assertRaises(ValueError):
            review.run(self.env, self.api)
        self.assertFalse(self.requests)


if __name__ == "__main__":
    unittest.main()
