import unittest

from knowledge.milvus_kb import (
    MedicalKnowledgeBase,
    expand_medical_query,
    medical_query_intent_terms,
    rerank_hybrid_results,
)


class HybridRetrievalTests(unittest.TestCase):
    def test_query_expansion_adds_english_drug_alias(self):
        expanded = expand_medical_query("氯沙坦在怀孕期间有什么风险？")
        self.assertIn("losartan", expanded)
        self.assertIn("pregnancy", expanded)
        self.assertIn(
            "nhc_diabetes_diet_guide_faq_2023",
            expand_medical_query("成人糖尿病食养指南问答对食盐有什么建议"),
        )

    def test_symptom_aliases_remain_intent_after_drug_identity_is_removed(self):
        terms = medical_query_intent_terms(
            "服用阿托伐他汀时出现肌肉疼痛、压痛或无力，应关注横纹肌溶解风险吗？"
        )
        self.assertIn("rhabdomyolysis", terms)
        self.assertIn("myopathy", terms)
        self.assertNotIn("atorvastatin", terms)

    def test_exact_document_metadata_beats_unrelated_dense_hit(self):
        results = rerank_hybrid_results(
            "氨氯地平最常见的不良反应是什么？",
            [
                {
                    "id": 1,
                    "content": "Generic discussion of adverse reactions.",
                    "score": 0.95,
                    "metadata": {"filename": "empagliflozin_label.pdf", "document_record_id": 1},
                },
                {
                    "id": 2,
                    "content": "The most common adverse reaction is edema.",
                    "score": 0.55,
                    "metadata": {"filename": "fda_amlodipine_label.pdf", "document_record_id": 2},
                },
            ],
            top_k=2,
        )
        self.assertEqual(results[0]["id"], 2)

    def test_hybrid_results_are_document_diverse(self):
        results = rerank_hybrid_results(
            "losartan",
            [
                {"id": 1, "content": "a", "score": 0.9, "metadata": {"document_record_id": 10}},
                {"id": 2, "content": "b", "score": 0.8, "metadata": {"document_record_id": 10}},
                {"id": 3, "content": "c", "score": 0.7, "metadata": {"document_record_id": 11}},
            ],
            top_k=3,
        )
        self.assertEqual([item["id"] for item in results], [1, 3])

    def test_specific_guide_identifier_outranks_generic_diabetes_document(self):
        results = rerank_hybrid_results(
            "成人糖尿病食养指南问答对每日烹调油和食盐用量有什么建议？",
            [
                {"id": 1, "content": "糖尿病", "score": 0.9, "metadata": {"filename": "generic_diabetes.pdf"}},
                {
                    "id": 2,
                    "content": "每日烹调油使用量宜控制在25g以内，食盐每日不宜超过5g。",
                    "score": 0.5,
                    "metadata": {"filename": "nhc_diabetes_diet_guide_faq_2023.pdf"},
                },
            ],
            top_k=2,
        )
        self.assertEqual(results[0]["id"], 2)

    def test_answer_chunk_beats_cover_chunk_within_same_named_guide(self):
        query = "成人糖尿病食养指南问答对每日烹调油和食盐用量有什么建议？"
        filename = "nhc_diabetes_diet_guide_faq_2023.pdf"
        results = rerank_hybrid_results(
            query,
            [
                {
                    "id": 1,
                    "content": "《成人糖尿病食养指南（2023年版）》制定的目的和意义是什么？",
                    "score": 0.85,
                    "metadata": {"filename": filename, "chunk_id": 1},
                },
                {
                    "id": 2,
                    "content": "每日烹调油使用量宜控制在25g以内、食盐用量每日不宜超过5g。",
                    "score": 0.55,
                    "metadata": {"filename": filename, "chunk_id": 29},
                },
            ],
            top_k=1,
        )
        self.assertEqual(results[0]["id"], 2)

    def test_corpus_filter_is_validated_and_composed(self):
        expression = MedicalKnowledgeBase._type_filter("drug_label", "medix-minibench-v0.1")
        self.assertIn('"type\\": \\"drug_label', expression)
        self.assertIn('"corpus_id\\": \\"medix-minibench-v0.1', expression)
        with self.assertRaises(ValueError):
            MedicalKnowledgeBase._type_filter("drug_label", 'bad" or true')


if __name__ == "__main__":
    unittest.main()
