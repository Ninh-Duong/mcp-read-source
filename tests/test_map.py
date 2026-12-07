from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from test_index import write_repo

PROJECTS = {
    "src/Api/Shop.Api.csproj": """<Project Sdk="Microsoft.NET.Sdk.Web">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework><RootNamespace>Shop.Api</RootNamespace></PropertyGroup>
  <ItemGroup>
    <PackageReference Include="MediatR" Version="12.0.0" />
    <ProjectReference Include="..<BS>Services<BS>Shop.Services.csproj" />
    <ProjectReference Include="..<BS>Core<BS>Shop.Core.csproj" />
    <ProjectReference Include="..<BS>Missing<BS>Elsewhere.csproj" />
  </ItemGroup>
</Project>
""",
    "src/Services/Shop.Services.csproj": """<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup>
</Project>
""",
    # the old style: an msbuild namespace, an explicit assembly name and OutputType
    "src/Core/Shop.Core.csproj": """<?xml version="1.0" encoding="utf-8"?>
<Project xmlns="http://schemas.microsoft.com/developer/msbuild/2003" ToolsVersion="15.0">
  <PropertyGroup><AssemblyName>Shop.Core.Grpc</AssemblyName><OutputType>Exe</OutputType>
    <TargetFramework>net6.0</TargetFramework></PropertyGroup>
</Project>
""",
    "src/Handlers/Shop.Handlers.csproj": '<Project Sdk="Microsoft.NET.Sdk.Worker"></Project>\n',
    "src/Evil/Evil.csproj": '<!DOCTYPE p [<!ENTITY a "aaaa">]><Project Sdk="Microsoft.NET.Sdk">&a;</Project>\n',
}


class MapTest(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_read_source.server import SourceReader

        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp)
        self.root = self.temp / "repo"
        write_repo(self.root)
        for relative, content in PROJECTS.items():
            (self.root / relative).parent.mkdir(parents=True, exist_ok=True)
            (self.root / relative).write_text(content.replace("<BS>", chr(92)), encoding="utf-8")
        self.reader = SourceReader({"shop": self.root}, context_dir=self.temp / "ai-context")
        self.addCleanup(self.reader.store.close)

    def test_the_overview_has_one_row_per_project_with_counts_and_dependencies(self) -> None:
        text = self.reader.map("shop")
        self.assertIn("services: 4 | entries: http 2, grpc 1, mediatr 1 | not inside any project: http 1", text)
        self.assertIn("| Shop.Api | web | src/Api | 1 | 0 | 0 | Shop.Core.Grpc, Shop.Services |", text)
        self.assertIn("| Shop.Core.Grpc | exe | src/Core | 0 | 1 | 0 | - |", text)
        self.assertIn("| Shop.Handlers | worker | src/Handlers | 0 | 0 | 1 | - |", text)
        self.assertIn("| Shop.Services | lib | src/Services | 0 | 0 | 0 | - |", text)
        self.assertNotIn("Evil", text)  # a project that declares a DTD is not parsed
        self.assertNotIn("Elsewhere", text)  # references outside the repository are not services

    def test_one_service_lists_its_entries_packages_and_neighbours(self) -> None:
        text = self.reader.map("shop", "api")
        self.assertIn("service: Shop.Api | kind: web | dir: src/Api | target: net8.0 | root namespace: Shop.Api", text)
        self.assertIn("depends on: Shop.Core.Grpc, Shop.Services | depended on by: -", text)
        self.assertIn("packages: MediatR", text)
        self.assertIn("- GET /api/Acb/{id} \u2192 AcbController.Get  src/Api/AcbController.cs:12-18", text)
        self.assertIn("depended on by: Shop.Api", self.reader.map("shop", "Shop.Services"))

    def test_service_names_tolerate_fragments_and_typos(self) -> None:
        from mcp_read_source.graph import GraphError

        self.assertIn("service: Shop.Handlers", self.reader.map("shop", "handlres"))
        with self.assertRaises(GraphError) as caught:
            self.reader.map("shop", "shop")
        self.assertIn("Several services match", str(caught.exception))
        with self.assertRaises(GraphError) as caught:
            self.reader.map("shop", "zzz")
        self.assertIn("Known: ", str(caught.exception))

    def test_find_entry_filters_and_labels_by_service_and_locate_names_it(self) -> None:
        everything = self.reader.find_entry("shop", "acb")["matches"]
        self.assertEqual({match["service"] for match in everything if match["kind"] == "http"}, {"Shop.Api"})
        only_core = self.reader.find_entry("shop", "get", service="core")
        self.assertEqual([match["name"] for match in only_core["matches"]], ["CoreProto.GetItem"])
        located = self.reader.locate("shop", "at X.Get() in /app/src/Api/AcbController.cs:line 15")
        self.assertEqual(located["frames"][0]["service"], "Shop.Api")
        self.assertNotIn(str(self.temp), json.dumps(located))

    def test_a_repository_without_projects_reports_that_and_keeps_entries_unlabelled(self) -> None:
        for relative in PROJECTS:
            (self.root / relative).unlink()
        text = self.reader.map("shop")
        self.assertIn("No project files are indexed", text)
        self.assertNotIn("service", self.reader.find_entry("shop", "acb")["matches"][0])

    def test_a_project_nested_inside_another_owns_its_own_files(self) -> None:
        nested = self.root / "src" / "Api" / "Admin" / "Shop.Admin.csproj"
        nested.parent.mkdir(parents=True)
        nested.write_text('<Project Sdk="Microsoft.NET.Sdk.Web"></Project>' + chr(10), encoding="utf-8")
        (nested.parent / "AdminController.cs").write_text(
            'namespace Shop.Admin;' + chr(10) + '[ApiController]' + chr(10) + 'public class AdminController : ControllerBase' + chr(10)
            + '{' + chr(10) + '    [HttpGet("admin")]' + chr(10) + '    public IActionResult Index() => Ok();' + chr(10) + '}' + chr(10),
            encoding="utf-8")
        by_name = {m["name"]: m.get("service") for m in self.reader.find_entry("shop", "admin")["matches"]}
        self.assertEqual(set(by_name.values()), {"Shop.Admin"})
        self.assertEqual(self.reader.find_entry("shop", "acb")["matches"][0]["service"], "Shop.Api")

    def test_bad_input(self) -> None:
        from mcp_read_source.server import SourceReadError

        with self.assertRaises(SourceReadError):
            self.reader.map("shop", "")
        with self.assertRaises(SourceReadError):
            self.reader.find_entry("shop", "acb", service=3)


if __name__ == "__main__":
    unittest.main()
