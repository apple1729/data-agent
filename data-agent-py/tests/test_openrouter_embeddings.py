from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from app import settings
from app.retrieval import embeddings


class EmbeddingTests(TestCase):
    def setUp(self):
        config = patch.multiple(settings, USE_OPENROUTER=True, EMBEDDING_MODEL="baai/bge-m3",
                                EMBEDDING_DIMENSIONS=1024)
        config.start()
        self.addCleanup(config.stop)

    @patch.object(embeddings, "_get_client")
    def test_native_dimensions_and_order(self, client):
        create = client.return_value.embeddings.create
        create.return_value.data = [SimpleNamespace(index=i, embedding=[i]*1024) for i in (1,0)]
        rows = embeddings.embed_texts(["one","two"])
        self.assertEqual([row[0] for row in rows],[0,1])
        self.assertNotIn("dimensions",create.call_args.kwargs)
        self.assertEqual(create.call_args.kwargs["model"], "baai/bge-m3")

    @patch.object(embeddings, "_get_client")
    def test_wrong_dimension(self, client):
        client.return_value.embeddings.create.return_value.data = [SimpleNamespace(index=0, embedding=[1])]
        with self.assertRaises(ValueError):
            embeddings.embed_one("test")

    @patch.object(settings,"EMBEDDING_MODEL","text-embedding-v4")
    @patch.object(embeddings, "_get_client")
    def test_no_model_mixing(self, client):
        with self.assertRaises(ValueError):
            embeddings.embed_one("test")
        client.assert_not_called()
