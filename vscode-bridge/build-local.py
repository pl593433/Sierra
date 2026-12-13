"""Package a compiled extension as a VSIX using only the Python standard library."""

import json
from pathlib import Path
from xml.etree import ElementTree as XML
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent


def package():
    metadata = json.loads((ROOT / "package.json").read_text())
    main = ROOT / metadata["main"]
    if not main.is_file():
        raise SystemExit("Build the TypeScript extension before packaging.")
    manifest = XML.Element("PackageManifest", Version="2.0.0",
                           xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011")
    details = XML.SubElement(manifest, "Metadata")
    XML.SubElement(details, "Identity", Id=metadata["name"], Version=metadata["version"],
                   Language="en-US", Publisher=metadata["publisher"])
    for name in ("DisplayName", "Description"):
        key = name[0].lower() + name[1:]
        XML.SubElement(details, name).text = metadata[key]
    XML.SubElement(details, "Categories").text = ",".join(metadata["categories"])
    properties = XML.SubElement(details, "Properties")
    XML.SubElement(properties, "Property", Id="Microsoft.VisualStudio.Code.Engine", Value=metadata["engines"]["vscode"])
    targets = XML.SubElement(manifest, "Installation")
    XML.SubElement(targets, "InstallationTarget", Id="Microsoft.VisualStudio.Code")
    assets = XML.SubElement(manifest, "Assets")
    XML.SubElement(assets, "Asset", Type="Microsoft.VisualStudio.Code.Manifest",
                   Path="extension/package.json", Addressable="true")
    XML.SubElement(assets, "Asset", Type="Microsoft.VisualStudio.Services.Content.Details",
                   Path="extension/README.md", Addressable="true")
    types = XML.Element("Types", xmlns="http://schemas.openxmlformats.org/package/2006/content-types")
    for ext, content in {"json": "application/json", "js": "application/javascript",
                         "vsixmanifest": "text/xml", "md": "text/markdown",
                         "txt": "text/plain"}.items():
        XML.SubElement(types, "Default", Extension=ext, ContentType=content)
    destination = ROOT / f"{metadata['name']}-{metadata['version']}.vsix"
    with ZipFile(destination, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("extension.vsixmanifest", XML.tostring(manifest, encoding="utf-8", xml_declaration=True))
        archive.writestr("[Content_Types].xml", XML.tostring(types, encoding="utf-8", xml_declaration=True))
        for entry in [ROOT / "package.json", ROOT / "README.md", ROOT / "LICENSE.txt", *sorted(main.parent.glob("*.js"))]:
            archive.write(entry, f"extension/{entry.relative_to(ROOT).as_posix()}")
    print(destination)


if __name__ == "__main__":
    package()
