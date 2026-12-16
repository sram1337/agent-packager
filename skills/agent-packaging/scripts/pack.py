"""Build an explicit, reviewable agent file set through Microsoft APM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZipInfo, BadZipFile


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    d = dict(pairs)
    require(len(d) == len(pairs), "duplicate JSON key")
    return d


def valid_name(name):
    require(isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", name)
            and len(name) <= 60, "expected lowercase, hyphen-separated names")
    require(not re.fullmatch(r"(con|aux|prn|nul|com\d|lpt\d)",name), "reserved device name")
    return name


def check_text(text):
    require("\x00" not in text and not re.search(
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----|(?im:^\s*(?:export\s+)?[\w-]*(?:PASSWORD|SECRET|API_KEY|TOKEN)\s*=\s*['\"]?[^\s$'\"]{8,})", text),
        "binary or possible secret refused")


def source(root, path):
    require(isinstance(path, str) and path and len(path) <= 220, "invalid source path")
    file = root
    for i, part in enumerate(path.split("/")):
        resource_dir = i == 0 and part in {".pi", ".apm", ".agents", ".claude"} and path.startswith(part+"/skills/")
        require(resource_dir or (re.fullmatch(r"[A-Za-z0-9_][a-zA-Z0-9_.-]*", part) and not part.endswith(".")),
                "expected portable relative file path without hidden files")
        require(not re.search(r"(?i)^(?:node_modules|venv|sessions?|logs?|inventory|secrets?|credentials?|"
                              r"cookies?|auth|tokens?|passwords?|private|id_rsa|con|aux|prn|nul|com\d|lpt\d)(?:[._-]|$)", part),
                "private, reserved or generated path refused")
        file /= part
        require(not file.is_symlink() and not (getattr(file.lstat(), "st_file_attributes", 0) & 1024),
                "links and reparse points refused")
    require(file.is_file() and file.stat().st_nlink == 1 and file.resolve().is_relative_to(root),
            "expected a regular unlinked file inside the source")
    require(file.suffix.lower() in {".md", ".txt", ".py", ".js", ".mjs", ".ts", ".cjs", ".json",
                                  ".toml", ".yml", ".yaml", ".csv", ".sh"}, "unsupported file type")
    require(file.stat().st_size <= 24_000_000, "file too large")
    data = file.read_bytes()
    check_text(data.decode("utf-8"))
    return data


def prepare(plan):
    p = json.loads(plan.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    require(set(p) == {"name", "version", "description", "instructions", "skills", "requires", "omissions"},
            "invalid plan fields")
    name = valid_name(p["name"])
    require(re.fullmatch(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)", p["version"]), "use x.y.z")
    require(isinstance(p["description"], str) and p["description"].strip()
            and p["description"].isprintable() and len(p["description"]) <= 400, "invalid description")
    check_text(p["description"])
    for key in ("requires", "omissions"):
        require(isinstance(p[key], list) and all(isinstance(x, str) and x.strip() for x in p[key]),
                "expected a list of reviewed strings")
        for item in p[key]:
            check_text(item)
    root = plan.resolve().parent
    role = source(root, p["instructions"]).decode("utf-8").strip()
    require(role and not role.startswith("---") and "$ARGUMENTS" not in role,
            "use plain role Markdown without frontmatter or prompt placeholders")
    desc = json.dumps(p["description"], ensure_ascii=False)
    files = {
        f"agents/{name}.agent.md": f"---\nname: {name}\ndescription: {desc}\n---\n\n{role}\n".encode(),
        f"commands/{name}.md": f"---\ndescription: {desc}\n---\n\n{role}\n\nUser request: $ARGUMENTS\n".encode()
    }
    require(isinstance(p["skills"], dict) and p["skills"], "declare at least one skill")
    for skill, paths in p["skills"].items():
        valid_name(skill)
        require(isinstance(paths, list) and all(isinstance(x, str) for x in paths), "invalid skill list")
        anchors = [x for x in paths if x.split("/")[-1] == "SKILL.md"]
        require(len(anchors) == 1, "each skill needs one SKILL.md")
        prefix = anchors[0][:-len("SKILL.md")]
        for path in paths:
            require(path.startswith(prefix), "skill file outside SKILL.md directory")
            target = "skills/" + skill + "/" + path[len(prefix):]
            require(target.lower() not in {k.lower() for k in files}, "duplicate portable destination")
            data = source(root, path)
            if path == anchors[0]:
                head = data.decode().split("---", 2)
                require(len(head) == 3 and not head[0] and re.search(r"(?m)^name:\s*"+skill+r"\s*$", head[1])
                        and re.search(r"(?m)^description:[ \t]*\S", head[1]), "skill name or description mismatch")
            files[target] = data
    require(sum(map(len, files.values())) < 64_000_000, "package exceeds 64 MB")
    return p, files


def isolated(home):
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH","SYSTEMROOT","WINDIR","COMSPEC","PATHEXT","LANG","LC_ALL"}}
    for key in ("HOME","USERPROFILE","APPDATA","LOCALAPPDATA","APM_HOME","XDG_CONFIG_HOME",
                "XDG_CACHE_HOME","XDG_DATA_HOME","TMP","TEMP","TMPDIR"):
        loc = home if key in {"HOME","USERPROFILE"} else home/key
        loc.mkdir(parents=True, exist_ok=True)
        env[key] = str(loc)
    env.update(CI="true", DO_NOT_TRACK="1", APM_NO_UPDATE_CHECK="1", NO_COLOR="1")
    return env


def build(p, files, apm, stem):
    exe = shutil.which(apm)
    require(exe, "Microsoft APM CLI missing. Set --apm to the executable.")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env = isolated(root/"home")
        stage = root/"project"
        stage.mkdir()
        manifest = {k: p[k] for k in ("name","version","description")}
        manifest.update(targets=["codex","pi"], dependencies={"apm":[],"mcp":[]}, includes="auto")
        (stage/"apm.yml").write_text(json.dumps(manifest), encoding="utf-8")
        for key, data in files.items():
            if key.startswith("commands/"):
                key = "prompts/"+p["name"]+".prompt.md"
            path = stage/".apm"/key
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        result = subprocess.run([str(Path(exe).resolve()),"pack","--offline","--format","claude-plugin","--archive"],
                                cwd=stage, env=env, capture_output=True, timeout=120)
        require(result.returncode == 0, "APM pack failed. Check CLI version, manifest and approved files.")
        with ZipFile(stage/"build"/(stem+".zip")) as z:
            names = z.namelist()
            require(len(names) == len(set(names)) and all(n.startswith(stem+"/") for n in names),
                    "unexpected APM bundle layout")
            packed = {n[len(stem)+1:]:z.read(n) for n in names}
        require(set(packed)==set(files)|{"plugin.json","apm.lock.yaml"}, "APM added or omitted files")
        for path, data in files.items():
            require(packed[path] == data, "APM changed approved bytes")
        lock, count = re.subn(rb"(?m)^  packed_at: [^\n]+", b"  packed_at: '1980-01-01T00:00:00+00:00'",
                              packed["apm.lock.yaml"])
        require(count == 1, "unsupported APM lockfile")
        packed["apm.lock.yaml"] = lock
        require(json.loads(packed["plugin.json"])=={k:p[k] for k in ("name","version","description")},
                "unexpected plugin metadata")
        path = root/"canonical.zip"
        with ZipFile(path,"w") as z:
            for key, data in sorted(packed.items()):
                info = ZipInfo(stem+"/"+key)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                z.writestr(info, data)
        return path.read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check","build","verify"])
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, default=Path("dist"))
    parser.add_argument("--apm", default="apm")
    args = parser.parse_args()
    p, files = prepare(args.plan)
    stem = p["name"]+"-"+p["version"]
    bundle, record = args.out/(stem+".zip"), args.out/(stem+".report.json")
    report = {"name":p["name"], "version":p["version"], "requires":p["requires"], "omissions":p["omissions"],
              "payload":{k:sha(v) for k,v in files.items()}, "activation":{"pi":"/"+p["name"],"agent":p["name"]}}
    if args.command != "check":
        archive = build(p, files, args.apm, stem)
        report["archive_sha256"] = sha(archive)
        data = (json.dumps(report, indent=2, sort_keys=True)+"\n").encode()
        if args.command=="verify":
            require(bundle.read_bytes()==archive and record.read_bytes()==data, "archive or report differs from rebuilt output")
        else:
            args.out.mkdir(exist_ok=True, parents=True)
            require(not bundle.exists() and not record.exists(), "choose an empty output or a new version")
            with bundle.open("xb") as f:
                f.write(archive)
            with record.open("xb") as f:
                f.write(data)
    print(json.dumps(report,indent=2,sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except (OSError, TypeError, KeyError, ValueError, BadZipFile, subprocess.TimeoutExpired) as error:
        print("Packaging stopped:", str(error) if type(error) is ValueError else type(error).__name__, file=sys.stderr)
        sys.exit(1)
