import stat, tempfile, unittest, zipfile
from pathlib import Path
from scripts.safe_extract_archive import safe_extract

class SafeArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.archive=self.root/"a.zip"; self.out=self.root/"out"
    def tearDown(self): self.tmp.cleanup()
    def write(self,items):
        with zipfile.ZipFile(self.archive,"w") as z:
            for name,data,mode in items:
                i=zipfile.ZipInfo(name)
                if mode is not None: i.external_attr=mode<<16
                z.writestr(i,data)
    def reject(self):
        with self.assertRaises((ValueError,OSError)): safe_extract(self.archive,self.out)
    def test_valid(self):
        self.write([("project/",b"",stat.S_IFDIR|0o755),("project/a.txt",b"ok",stat.S_IFREG|0o644)])
        safe_extract(self.archive,self.out)
        self.assertEqual((self.out/"project/a.txt").read_text(),"ok")
    def test_parent_traversal(self): self.write([("../escape",b"x",None)]); self.reject()
    def test_absolute(self): self.write([("/tmp/escape",b"x",None)]); self.reject()
    def test_backslash(self): self.write([(r"..\\escape",b"x",None)]); self.reject()
    def test_git_metadata(self): self.write([(".git/config",b"x",None)]); self.reject()
    def test_case_collision(self): self.write([("A",b"a",None),("a",b"b",None)]); self.reject()
    def test_file_directory_conflict(self): self.write([("node",b"x",None),("node/child",b"y",None)]); self.reject()
    def test_symlink(self): self.write([("link",b"target",stat.S_IFLNK|0o777)]); self.reject()
    def test_drive_path(self): self.write([("C:/escape",b"x",None)]); self.reject()
    def test_compression_ratio(self):
        with zipfile.ZipFile(self.archive,"w",compression=zipfile.ZIP_DEFLATED) as z: z.writestr("zeros",b"0"*(2*1024*1024))
        self.reject()

class WorkflowPermissionTests(unittest.TestCase):
    def test_archive_parsing_has_read_only_repository_permissions(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/unpack-archive.yml").read_text()
        lines = workflow.splitlines()
        global_permissions = lines.index("permissions:")
        self.assertEqual(lines[global_permissions + 1].strip(), "contents: read")
        validate_start = workflow.index("  validate:")
        propose_start = workflow.index("  propose:")
        validate = workflow[validate_start:propose_start]
        propose = workflow[propose_start:]
        self.assertNotIn("contents: write", validate)
        self.assertNotIn("pull-requests: write", validate)
        self.assertIn("contents: write", propose)
        self.assertIn("pull-requests: write", propose)
        self.assertIn("actions/upload-artifact@v4", validate)
        self.assertIn("actions/download-artifact@v4", propose)
        self.assertIn("git diff --cached --binary", validate)
        self.assertIn("git apply --index --binary", propose)
        self.assertNotIn("tar -xzf", propose)

if __name__=="__main__": unittest.main()
