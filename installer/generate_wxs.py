"""Generate WiX v7 .wxs component fragments following MSI-Packaging-Book rules.

Rules enforced:
- One component per file with deterministic uppercase GUIDs and explicit KeyPath="yes".
- Feature component ceiling: split cleanly across sub-features so every Feature has
  strictly fewer than 1600 components (default max 1000 per bucket).
- Advertised Start Menu and Desktop shortcuts pointing to WarrantyChecker.exe KeyPath.
- Clean uninstall removal for Start Menu folder + HKLM registry KeyPath.
"""

from __future__ import annotations

from pathlib import Path
import re
import uuid
import xml.etree.ElementTree as ET

# Fixed project namespace for deterministic uppercase Component GUIDs across builds.
_GUID_NAMESPACE = uuid.UUID("9C6E2E8E-6B9F-4C20-9A41-3E77F5D8C102")
_MAX_COMPONENTS_PER_FEATURE = 1000  # Strict book ceiling is 1600; keep strong headroom.
WXS_NS = "http://wixtoolset.org/schemas/v4/wxs"


def _det_guid(key: str) -> str:
    return "{" + str(uuid.uuid5(_GUID_NAMESPACE, key)).upper() + "}"


def _safe_id(prefix: str, key: str) -> str:
    digest = uuid.uuid5(_GUID_NAMESPACE, key).hex[:12].upper()
    slug = re.sub(r"[^A-Za-z0-9_]", "_", key)
    slug = slug[-32:] if len(slug) > 32 else slug
    return f"{prefix}_{slug}_{digest}"


def _feature_bucket(rel_posix: str) -> str:
    if rel_posix.startswith("_internal/ms-playwright/"):
        return "FeatChromiumRuntime"
    if rel_posix.startswith("_internal/playwright/"):
        return "FeatPlaywrightDriver"
    return "FeatAppCore"


def generate_harvest_wxs(dist_dir: Path, out_wxs: Path) -> dict[str, int]:
    dist_dir = dist_dir.resolve()
    if not (dist_dir / "WarrantyChecker.exe").exists():
        raise FileNotFoundError(f"Expected {dist_dir / 'WarrantyChecker.exe'} to exist.")

    files = sorted(
        p for p in dist_dir.rglob("*")
        if p.is_file()
        and p.name not in ("warranty_checker.log", "warranty_checkpoint.json")
        and not p.name.endswith("_warranty_results.csv")
    )

    # Map relative directory tuple -> Directory XML Id
    dir_ids: dict[tuple[str, ...], str] = {(): "INSTALLFOLDER"}
    dir_children: dict[tuple[str, ...], set[tuple[str, ...]]] = {(): set()}

    for file_path in files:
        rel_parts = file_path.relative_to(dist_dir).parts[:-1]
        cur: tuple[str, ...] = ()
        for part in rel_parts:
            nxt = cur + (part,)
            dir_children.setdefault(cur, set()).add(nxt)
            dir_children.setdefault(nxt, set())
            if nxt not in dir_ids:
                dir_ids[nxt] = _safe_id("DIR", "/".join(nxt))
            cur = nxt

    ET.register_namespace("", WXS_NS)
    root = ET.Element(f"{{{WXS_NS}}}Wix")

    # Fragment 1: Directory tree under INSTALLFOLDER
    frag_dirs = ET.SubElement(root, f"{{{WXS_NS}}}Fragment")
    dir_ref = ET.SubElement(frag_dirs, f"{{{WXS_NS}}}DirectoryRef", Id="INSTALLFOLDER")

    def _emit_dirs(parent_el: ET.Element, parent_key: tuple[str, ...]) -> None:
        for child_key in sorted(dir_children.get(parent_key, set())):
            dir_el = ET.SubElement(
                parent_el,
                f"{{{WXS_NS}}}Directory",
                Id=dir_ids[child_key],
                Name=child_key[-1],
            )
            _emit_dirs(dir_el, child_key)

    _emit_dirs(dir_ref, ())

    # Group component IDs by feature name (automatically sharding if > _MAX_COMPONENTS_PER_FEATURE)
    feature_groups: dict[str, list[str]] = {
        "FeatAppCore": [],
        "FeatPlaywrightDriver": [],
        "FeatChromiumRuntime": [],
    }

    # Fragment 2: ComponentGroups per bucket
    frag_comps = ET.SubElement(root, f"{{{WXS_NS}}}Fragment")
    comp_group_all = ET.SubElement(frag_comps, f"{{{WXS_NS}}}ComponentGroup", Id="AppFilesGroup")

    # Separate shortcut/cleanup component in Start Menu folder (non-file HKLM KeyPath + RemoveFolder)
    sm_comp_id = "CMP_StartMenuFolderCleanup"
    sm_comp = ET.SubElement(
        comp_group_all,
        f"{{{WXS_NS}}}Component",
        Id=sm_comp_id,
        Directory="StartMenuAppFolder",
        Guid=_det_guid("Component/StartMenuFolderCleanup"),
    )
    ET.SubElement(
        sm_comp,
        f"{{{WXS_NS}}}RemoveFolder",
        Id="RMV_StartMenuAppFolder",
        Directory="StartMenuAppFolder",
        On="uninstall",
    )
    ET.SubElement(
        sm_comp,
        f"{{{WXS_NS}}}RegistryValue",
        Root="HKLM",
        Key="Software\\Bulk Warranty Checker",
        Name="StartMenuFolder",
        Type="integer",
        Value="1",
        KeyPath="yes",
    )
    feature_groups["FeatAppCore"].append(sm_comp_id)

    for file_path in files:
        rel_path = file_path.relative_to(dist_dir)
        rel_posix = rel_path.as_posix()
        rel_dir = rel_path.parts[:-1]
        dir_id = dir_ids[rel_dir]

        is_main_exe = rel_posix == "WarrantyChecker.exe"
        comp_id = "CMP_MainExe" if is_main_exe else _safe_id("CMP", rel_posix)
        file_id = "FILE_MainExe" if is_main_exe else _safe_id("FIL", rel_posix)

        comp_el = ET.SubElement(
            comp_group_all,
            f"{{{WXS_NS}}}Component",
            Id=comp_id,
            Directory=dir_id,
            Guid=_det_guid(f"Component/{rel_posix}"),
        )
        ET.SubElement(
            comp_el,
            f"{{{WXS_NS}}}File",
            Id=file_id,
            Source=str(file_path),
            KeyPath="yes",
        )

        # Advertised shortcuts owned by main executable component (triggers Windows Installer self-healing)
        if is_main_exe:
            ET.SubElement(
                comp_el,
                f"{{{WXS_NS}}}Shortcut",
                Id="SCT_StartMenuMain",
                Directory="StartMenuAppFolder",
                Name="Bulk Warranty Checker",
                Description="Bulk hardware warranty lookup using Chromium",
                Advertise="yes",
                Icon="WarrantyCheckerIcon",
                WorkingDirectory="INSTALLFOLDER",
            )
            ET.SubElement(
                comp_el,
                f"{{{WXS_NS}}}Shortcut",
                Id="SCT_DesktopMain",
                Directory="DesktopFolder",
                Name="Bulk Warranty Checker",
                Description="Bulk hardware warranty lookup using Chromium",
                Advertise="yes",
                Icon="WarrantyCheckerIcon",
                WorkingDirectory="INSTALLFOLDER",
            )

        bucket = _feature_bucket(rel_posix)
        feature_groups[bucket].append(comp_id)

    # Shard any bucket exceeding _MAX_COMPONENTS_PER_FEATURE so every MSI Feature < 1600 components
    final_features: dict[str, list[str]] = {}
    for base_name, comp_ids in feature_groups.items():
        if len(comp_ids) <= _MAX_COMPONENTS_PER_FEATURE:
            final_features[base_name] = comp_ids
        else:
            for idx in range(0, len(comp_ids), _MAX_COMPONENTS_PER_FEATURE):
                part_num = (idx // _MAX_COMPONENTS_PER_FEATURE) + 1
                final_features[f"{base_name}_Part{part_num}"] = comp_ids[idx : idx + _MAX_COMPONENTS_PER_FEATURE]

    # Fragment 3: ComponentGroup per final feature so Package.wxs can reference them cleanly
    frag_feat_groups = ET.SubElement(root, f"{{{WXS_NS}}}Fragment")
    for feat_name, comp_ids in final_features.items():
        assert len(comp_ids) < 1600, f"Feature {feat_name} exceeds 1600 component ceiling ({len(comp_ids)})"
        cg = ET.SubElement(frag_feat_groups, f"{{{WXS_NS}}}ComponentGroup", Id=f"CG_{feat_name}")
        for cid in comp_ids:
            ET.SubElement(cg, f"{{{WXS_NS}}}ComponentRef", Id=cid)

    # Fragment 4: Top-level Feature references sub-features
    frag_features = ET.SubElement(root, f"{{{WXS_NS}}}Fragment")
    cg_feats = ET.SubElement(frag_features, f"{{{WXS_NS}}}Feature", Id="MainProductFeature", Title="Bulk Warranty Checker", Level="1", AllowAbsent="no", Display="expand")
    for feat_name in final_features:
        sub_feat = ET.SubElement(
            cg_feats,
            f"{{{WXS_NS}}}Feature",
            Id=feat_name,
            Title=feat_name,
            Level="1",
            AllowAbsent="no",
            Display="hidden",
        )
        ET.SubElement(sub_feat, f"{{{WXS_NS}}}ComponentGroupRef", Id=f"CG_{feat_name}")

    tree = ET.ElementTree(root)
    ET.indent(tree, space="  ")
    out_wxs.parent.mkdir(parents=True, exist_ok=True)
    tree.write(out_wxs, encoding="utf-8", xml_declaration=True)
    return {k: len(v) for k, v in final_features.items()}


if __name__ == "__main__":
    repo = Path(__file__).resolve().parent.parent
    counts = generate_harvest_wxs(
        repo / "dist" / "WarrantyChecker",
        repo / "installer" / "build" / "HarvestedFiles.wxs",
    )
    print("Generated HarvestedFiles.wxs feature counts:", counts)
