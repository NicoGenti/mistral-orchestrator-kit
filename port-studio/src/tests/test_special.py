import unittest

from mistralai.client.models import TextChunk, ThinkChunk

from workflows.special import _text_of


class TextOfTests(unittest.TestCase):
    def test_sdk_chunks_keep_only_text(self):
        content = [
            ThinkChunk(thinking=[TextChunk(text="reasoning")]),
            TextChunk(text="plan body"),
        ]

        self.assertEqual(_text_of(content), "plan body")

    def test_dict_and_string_chunks_remain_supported(self):
        content = [
            {"type": "text", "text": "first"},
            "second",
            {"type": "thinking", "thinking": [{"type": "text", "text": "hidden"}]},
        ]

        self.assertEqual(_text_of(content), "first\nsecond")


if __name__ == "__main__":
    unittest.main()
