import tempfile
import unittest
from pathlib import Path

from go_tutor.application.game_service import GameApplicationService
from go_tutor.infrastructure.advisor import MockLangChainAdvisor
from go_tutor.infrastructure.sqlite_repository import SQLiteGameRepository


class JosekiSgfLibraryTest(unittest.TestCase):
    """功能：验证内置定式 SGF 库可以被后端导入。"""

    def make_service(self):
        """功能：创建使用临时 SQLite 的应用服务。

        入参：无。
        出参：二元组，包含临时目录对象和已初始化应用服务。
        """
        temp_dir = tempfile.TemporaryDirectory()
        repository = SQLiteGameRepository(
            db_file=Path(temp_dir.name) / "go_tutor.sqlite",
            legacy_data_file=Path(temp_dir.name) / "sessions.json",
        )
        service = GameApplicationService(repository, MockLangChainAdvisor())
        service.bootstrap()
        return temp_dir, service

    def test_all_joseki_sgf_files_can_be_imported(self):
        """功能：验证 data/joseki 下所有 SGF 文件都可以导入。

        入参：无。
        出参：无；断言失败时 unittest 抛出异常。
        """
        fixtures_dir = Path(__file__).resolve().parents[1] / "data" / "joseki"
        sgf_files = sorted(fixtures_dir.rglob("*.sgf"))
        self.assertGreater(len(sgf_files), 0)

        for sgf_file in sgf_files:
            with self.subTest(sgf_file=str(sgf_file.relative_to(fixtures_dir))):
                temp_dir, service = self.make_service()
                try:
                    result = service.import_sgf(sgf_file.read_text(encoding="utf-8"))
                    self.assertGreater(result["imported_moves"], 0)
                    self.assertEqual("chinese", result["game"].get("rule_set"))
                finally:
                    temp_dir.cleanup()


if __name__ == "__main__":
    unittest.main()
