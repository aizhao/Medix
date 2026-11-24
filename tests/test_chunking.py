import unittest

from knowledge.chunking import ChunkPolicy, TokenCounter, split_table_text, split_text


class ChunkingSafetyTests(unittest.TestCase):
    def test_long_table_row_is_hard_split_below_model_limit(self):
        policy = ChunkPolicy(max_tokens=32, overlap_tokens=4, min_tokens=8)
        text = "字段一\n字段二\n" + ("高血压治疗建议" * 30)
        chunks = split_table_text(text, policy=policy, tokenizer=None)
        counter = TokenCounter(tokenizer=None)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(counter.count(chunk) <= policy.max_tokens for chunk in chunks))

    def test_large_header_and_first_row_are_not_forced_into_one_chunk(self):
        policy = ChunkPolicy(max_tokens=32, overlap_tokens=4, min_tokens=8)
        text = ("表" * 15) + "\n" + ("头" * 10) + "\n" + ("值" * 20)
        chunks = split_table_text(text, policy=policy, tokenizer=None)
        counter = TokenCounter(tokenizer=None)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(counter.count(chunk) <= policy.max_tokens for chunk in chunks))

    def test_token_count_disables_transformers_overlength_warning(self):
        class FakeTokenizer:
            def __init__(self):
                self.kwargs = None

            def encode(self, text, **kwargs):
                self.kwargs = kwargs
                return list(range(len(text)))

        tokenizer = FakeTokenizer()
        self.assertEqual(TokenCounter(tokenizer=tokenizer).count("12345"), 5)
        self.assertFalse(tokenizer.kwargs["verbose"])

    def test_overlap_never_pushes_next_unit_over_limit(self):
        policy = ChunkPolicy(
            max_tokens=64,
            overlap_tokens=16,
            min_tokens=8,
            topic_boundary_threshold=-1,
        )
        text = ("甲" * 15) + "。\n" + ("乙" * 60) + "。"
        chunks = split_text(text, policy=policy, tokenizer=None)
        counter = TokenCounter(tokenizer=None)
        self.assertTrue(all(counter.count(chunk) <= policy.max_tokens for chunk in chunks))

    def test_decode_expansion_is_shrunk_to_real_model_limit(self):
        class ExpandingDecodeTokenizer:
            def encode(self, text, **kwargs):
                # Decoded spaces become additional tokens when encoded again,
                # matching the behaviour seen in malformed PDF CID text.
                return [char for char in text if char != " "] + ["space"] * text.count(" ")

            def decode(self, ids, **kwargs):
                return " ".join(str(token) for token in ids)

        tokenizer = ExpandingDecodeTokenizer()
        policy = ChunkPolicy(max_tokens=16, overlap_tokens=2, min_tokens=4)
        chunks = split_text("abcdefghijklmnopqrstuvwx", policy=policy, tokenizer=tokenizer)
        counter = TokenCounter(tokenizer=tokenizer)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(counter.count(chunk) <= policy.max_tokens for chunk in chunks))

    def test_hard_split_never_decodes_away_medical_terms(self):
        class LossyTokenizer:
            def encode(self, text, **kwargs):
                return list(text)

            def decode(self, ids, **kwargs):
                return "[UNK]"

        text = "Metformin diarrhea nausea flatulence indigestion abdominal discomfort " * 4
        tokenizer = LossyTokenizer()
        policy = ChunkPolicy(max_tokens=40, overlap_tokens=4, min_tokens=8)
        chunks = split_text(text, policy=policy, tokenizer=tokenizer)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(chunk in text for chunk in chunks))
        self.assertNotIn("[UNK]", " ".join(chunks))
        self.assertIn("Metformin", chunks[0])


if __name__ == "__main__":
    unittest.main()
