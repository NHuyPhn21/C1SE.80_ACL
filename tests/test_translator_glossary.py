import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from ai_core.translator import (
    _prepare_deepl_glossary_xml,
    _restore_deepl_glossary_xml,
    translate_batch_dict,
)
from backend.database import Base
from backend.models import Project, User
from services.settings_service import SettingsService


class TranslatorGlossaryTests(unittest.TestCase):
    def setUp(self) -> None:
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(engine)
        self.session_factory = sessionmaker(bind=engine)
        db = self.session_factory()
        user = User(
            username="Owner",
            email="owner@acl.local",
            password_hash="hashed",
        )
        db.add(user)
        db.flush()
        project = Project(owner_id=user.id, title="One Piece")
        db.add(project)
        db.commit()
        self.project_id = project.id
        db.close()

        self.settings = SettingsService(
            self.session_factory,
            encryption_secret="glossary-test-secret",
            initialize_database=False,
        )
        self.settings.save_api_key(self.project_id, "deepl", "deepl-test-key:fx")
        self.settings.create_glossary(self.project_id, "先生", "Tiên sinh")
        self.settings.create_glossary(self.project_id, "大先生", "Đại tiên sinh")
        self.settings.create_glossary(self.project_id, "ルフィ", "Luffy")

    def test_longest_term_priority_and_xml_keep_wrapping(self) -> None:
        pairs = [
            ("大先生", "Đại tiên sinh"),
            ("ルフィ", "Luffy"),
            ("先生", "Tiên sinh"),
        ]
        xml_out, used = _prepare_deepl_glossary_xml(
            "ルフィ先生と大先生 <100%>", pairs
        )
        self.assertTrue(used)
        self.assertEqual(
            xml_out,
            "<keep>Luffy</keep> <keep>Tiên sinh</keep>と<keep>Đại tiên sinh</keep> &lt;100%&gt;",
        )

        restored = _restore_deepl_glossary_xml(
            "Chào<keep>Luffy</keep> <keep>Tiên sinh</keep> và <keep>Đại tiên sinh</keep> &lt;100%&gt; !",
            pairs,
        )
        self.assertEqual(
            restored,
            "Chào Luffy Tiên sinh và Đại tiên sinh <100%>!",
        )

    @patch("services.settings_service.SettingsService")
    @patch("ai_core.translator._deepl_client")
    def test_deepl_batch_receives_xml_glossary_and_page_context(
        self, mock_deepl_factory: MagicMock, mock_settings_cls: MagicMock
    ) -> None:
        mock_settings_cls.return_value = self.settings
        fake_client = MagicMock()
        fake_client.translate_text.return_value = [
            SimpleNamespace(text="<keep>Luffy</keep> <keep>Tiên sinh</keep>, đi thôi!"),
            SimpleNamespace(text="Vâng ạ!"),
        ]
        mock_deepl_factory.return_value = fake_client

        ja_payload = {
            "101": "ルフィ先生、行こう！",
            "102": "はい！",
        }
        result = translate_batch_dict(ja_payload, project_id=self.project_id)

        self.assertEqual(
            result,
            {
                "101": "Luffy Tiên sinh, đi thôi!",
                "102": "Vâng ạ!",
            },
        )
        fake_client.translate_text.assert_called_once()
        args, kwargs = fake_client.translate_text.call_args
        self.assertEqual(
            args[0],
            ["<keep>Luffy</keep> <keep>Tiên sinh</keep>、行こう！", "はい！"],
        )
        self.assertEqual(kwargs["tag_handling"], "xml")
        self.assertEqual(kwargs["ignore_tags"], ["keep"])
        self.assertIn("Project glossary:", kwargs["context"])
        self.assertIn("先生 = Tiên sinh", kwargs["context"])


if __name__ == "__main__":
    unittest.main()
