import argparse
import json
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="Generate and render a self-contained synthetic Cutonaut project.")
    parser.add_argument("project", nargs="?", type=Path, default=Path("cutonaut-demo"))
    args = parser.parse_args()
    project = args.project.resolve()
    if (project / "project.json").exists():
        parser.error("Choose a fresh project directory")
    media = project / "media" / "Демонстрационная запись.mp4"
    media.parent.mkdir(parents=True, exist_ok=True)
    if media.exists():
        parser.error("Synthetic media name already exists")

    def cli(*command):
        run = subprocess.run([sys.executable, "-m", "cutonaut", "--project", str(project), "--json", *map(str, command)],
                             text=True, encoding="utf-8", stdout=subprocess.PIPE)
        if run.returncode:
            parser.exit(run.returncode, run.stdout)
        return json.loads(run.stdout)

    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
                    "-f", "lavfi", "-i", "testsrc2=s=640x360:r=24:d=2",
                    "-f", "lavfi", "-i", "smptebars=s=640x360:r=24:d=2",
                    "-f", "lavfi", "-i", "sine=f=430:r=48000:d=4",
                    "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]",
                    "-map", "[v]", "-map", "2:a", "-c:v", "libx264", "-c:a", "aac", str(media)], check=True)
    cli("init", "--id", "cutonaut_demo")
    cli("import", media, "--id", "demo_source")
    analysis_id = cli("analyze", "--skip-asr")["analysis_id"]
    package = cli("export", analysis_id)
    for template in ("edit_plan.json", "keyframes.json", "evidence_request.json"):
        doc = json.loads((Path(__file__).resolve().parents[1] / "cutonaut" / "examples" / template).read_text(encoding="utf-8"))
        doc["analysis_id"] = analysis_id
        (project / template).write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    cli("evidence", project / "evidence_request.json", "--allow-media")
    cli("compile", project / "edit_plan.json")
    preview = cli("preview", project / "edit_plan.json")
    final = cli("render", project / "edit_plan.json")
    keyframes = cli("render", project / "keyframes.json", "--encoder", "cpu")
    print(json.dumps({"analysis_package": package["package"], "preview": preview["output"],
                      "output": final["output"], "report": final["report_file"],
                      "keyframes_output": keyframes["output"],
                      "status": final["report"]["status"]}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
