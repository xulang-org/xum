#!/usr/bin/env python3
"""
End-to-end verification suite for xum Agent-Native Media Runtime (Groups 1..12):
  1.  Tool discovery: `xum schema`, `xum catalog`, `xum skill`, OpenAI/Anthropic/Gemini/MCP exports
  2.  Guardrails: `--sandbox-dir`, `--no-clobber`, `--no-network`, typed error envelopes
  3.  Content-addressed cache: `xum watch` hit + `xum cache stats|clear`
  4.  Goal-driven delivery (`xum deliver` presets `shorts` 9:16 + `podcast` + `--dry-run`)
  5.  Target-size bitrate solver (`xum deliver --max-size` fits byte budget + `ffmpeg -v error` clean)
  6.  Declarative workflow DAG (`xum workflow` multi-step `$vars`/`$step.output`, `--dry-run`, `--progress ndjson`, `--checkpoint`)
  7.  FFmpeg -> workflow bridge (`xum --ffmpeg ... --emit-workflow | xum workflow -`)
  8.  Closed-loop QA auto-repair (`xum verify-edit --auto-fix` fixes faststart + LUFS -> PASS)
  9.  Layered video reader (`xum watch` overview + `[MM:SS.t]` timestamped sheet + `--range` drill-down)
  10. Cross-modal timeline search (`xum find --query` SRT, `--event`, `--ref-image`, `--export-edl` -> `xum timeline`)
  11. Async persistent jobs (`xum job submit / status / list / logs / wait / cancel`)
  12. MCP 2.0 Agent Profile (`--profile agent`, `Content-Length:` framing, `resources`, `prompts`, `ImageContent`, live `--mcp-http`)
"""

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
XUM = os.path.join(ROOT, "xum")


def run_cmd(cmd, expect_rc=0, label="", input_text=None, env=None):
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    proc = subprocess.run(cmd, cwd=ROOT, input=input_text, capture_output=True, text=True, env=merged_env)
    if expect_rc is not None and proc.returncode != expect_rc:
        raise AssertionError(
            f"[{label}] expected rc={expect_rc}, got {proc.returncode}\n"
            f"CMD: {' '.join(cmd)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return proc


def ffmpeg_decode_check(path):
    proc = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True, text=True)
    if proc.returncode != 0 or proc.stderr.strip():
        raise AssertionError(f"ffmpeg decode failed for {path}: rc={proc.returncode}, stderr={proc.stderr}")


def ffprobe_json(path):
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height:format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True,
    )
    return json.loads(proc.stdout)


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main():
    if not os.path.exists(XUM):
        raise SystemExit(f"missing binary: {XUM}; run `make build` first")

    passed = 0
    with tempfile.TemporaryDirectory(prefix="xum_agent_verify_") as tmp:
        clip_a = os.path.join(tmp, "clip_a.mp4")
        clip_long = os.path.join(tmp, "clip_long.mp4")
        sub_srt = os.path.join(tmp, "sub.srt")
        ref_png = os.path.join(tmp, "ref_frame.png")
        quiet_clip = os.path.join(tmp, "quiet_raw.mp4")

        # Fixtures
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=3.0:size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=3.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            clip_a,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc=duration=2.0:size=640x360:rate=30",
            "-f", "lavfi", "-i", "smptebars=duration=2.0:size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=1.2",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v];[2:a][3:a]concat=n=2:v=0:a=1[a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            clip_long,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=duration=2.0:size=640x360:rate=30",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2.0",
            "-af", "volume=-16dB",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
            quiet_clip,
        ], check=True)
        subprocess.run([
            "ffmpeg", "-y", "-v", "error", "-ss", "0.5", "-i", clip_long, "-vframes", "1", ref_png,
        ], check=True)
        with open(sub_srt, "w", encoding="utf-8") as f:
            f.write(
                "1\n00:00:00,200 --> 00:00:01,500\nWelcome to xum agent runtime\n\n"
                "2\n00:00:01,800 --> 00:00:02,900\nGPU zero copy video demo\n"
            )

        # Group 1: Discovery (schema, catalog, skill, provider formats)
        cat = json.loads(run_cmd([XUM, "catalog", "--json"], label="1a-catalog").stdout)
        names = {c["name"] for c in cat["commands"]}
        assert {"deliver", "workflow", "watch", "find", "verify-edit", "job", "cache", "ffmpeg", "live", "serve"}.issubset(names), names
        sch = json.loads(run_cmd([XUM, "schema", "deliver"], label="1b-schema-deliver").stdout)
        assert sch["mcp_tool"] == "xum_deliver", sch
        for fmt_name, root_key in [("openai", "tools"), ("anthropic", "tools"), ("gemini", "functionDeclarations"), ("mcp", "tools")]:
            td = json.loads(run_cmd([XUM, "schema", "--format", fmt_name], label=f"1c-fmt-{fmt_name}").stdout)
            assert len(td[root_key]) >= 10, (fmt_name, td)
        sk = run_cmd([XUM, "skill", "--profile", "agent"], label="1d-skill").stdout
        assert "xum workflow" in sk and "xum deliver" in sk
        passed += 1

        # Group 2: Guardrails (sandbox escape, no-clobber, no-network)
        sb_dir = os.path.join(tmp, "sandbox")
        os.makedirs(sb_dir, exist_ok=True)
        esc_out = os.path.join(tmp, "outside.mp4")
        p_sb = run_cmd([XUM, "deliver", clip_a, "-o", esc_out, "--target", "web", "--sandbox-dir", sb_dir, "--json"], expect_rc=2, label="2a-sandbox")
        ej = json.loads(p_sb.stdout)
        assert ej["ok"] is False and ej["error"]["code"] == "E_PATH_SANDBOX", ej
        p_nc = run_cmd([XUM, "deliver", clip_a, "-o", clip_a, "--target", "web", "--no-clobber", "--json"], expect_rc=2, label="2b-no-clobber")
        assert json.loads(p_nc.stdout)["error"]["code"] == "E_NO_CLOBBER"
        p_nn = run_cmd([XUM, "--ffmpeg", "-i", "http://127.0.0.1:9/a.mp4", "--no-network", os.path.join(tmp, "nn.mp4")], expect_rc=2, label="2c-no-network")
        assert "E_NETWORK_DISABLED" in p_nn.stderr or "network" in p_nn.stderr.lower(), p_nn.stderr
        passed += 1

        # Group 3: Content-Addressed Cache
        cdir = os.path.join(tmp, "cache_dir")
        env_cache = {"XUM_CACHE_DIR": cdir}
        w1 = json.loads(run_cmd([XUM, "watch", clip_a, "--json"], label="3a-watch-cold", env=env_cache).stdout)
        w2 = json.loads(run_cmd([XUM, "watch", clip_a, "--json"], label="3b-watch-warm", env=env_cache).stdout)
        assert w1["metadata"]["duration_sec"] == w2["metadata"]["duration_sec"], (w1, w2)
        cs = json.loads(run_cmd([XUM, "cache", "stats", "--dir", cdir, "--json"], label="3c-cache-stats").stdout)
        assert cs["entries"] >= 1, cs
        cc = json.loads(run_cmd([XUM, "cache", "clear", "--dir", cdir, "--json"], label="3d-cache-clear").stdout)
        assert cc["removed"] >= 1, cc
        passed += 1

        # Group 4: Goal-driven delivery presets (shorts 9:16 + podcast + dry-run)
        out_dry = os.path.join(tmp, "dry_out.mp4")
        d_dry = json.loads(run_cmd([XUM, "deliver", clip_a, "-o", out_dry, "--target", "shorts", "--dry-run", "--json"], label="4a-deliver-dry").stdout)
        assert d_dry["dry_run"] is True and not os.path.exists(out_dry) and d_dry["dst_width"] <= 1080 and d_dry["dst_height"] > d_dry["dst_width"], d_dry
        out_shorts = os.path.join(tmp, "shorts.mp4")
        d_sh = json.loads(run_cmd([XUM, "deliver", clip_a, "-o", out_shorts, "--target", "shorts", "--json"], label="4b-deliver-shorts").stdout)
        ffmpeg_decode_check(out_shorts)
        vs = [s for s in ffprobe_json(out_shorts)["streams"] if s["codec_type"] == "video"]
        assert vs[0]["height"] > vs[0]["width"], vs
        out_pod = os.path.join(tmp, "podcast.m4a")
        run_cmd([XUM, "deliver", clip_a, "-o", out_pod, "--target", "podcast", "--json"], label="4c-deliver-podcast")
        ffmpeg_decode_check(out_pod)
        passed += 1

        # Group 5: Target-Size Bitrate Solver
        out_budget = os.path.join(tmp, "slack_budget.mp4")
        max_b = 450 * 1024  # 450 KiB cap for 3s video
        d_sz = json.loads(run_cmd([XUM, "deliver", clip_a, "-o", out_budget, "--target", "slack", "--max-size", "450KB", "--json"], label="5-deliver-size").stdout)
        ffmpeg_decode_check(out_budget)
        actual_b = os.path.getsize(out_budget)
        assert actual_b <= 450000 and d_sz["fits_budget"] is True, (actual_b, d_sz)
        passed += 1

        # Group 6: Declarative Workflow DAG (--dry-run, --progress ndjson, --checkpoint resume)
        wf_json_path = os.path.join(tmp, "wf.json")
        wf_cp_path = os.path.join(tmp, "wf_cp.json")
        wf_out = os.path.join(tmp, "wf_final.mp4")
        with open(wf_json_path, "w", encoding="utf-8") as f:
            json.dump({
                "name": "agent_pipeline",
                "vars": {"src": clip_a, "final": wf_out},
                "steps": [
                    {"id": "cut", "op": "trim", "input": "$vars.src", "params": {"start_sec": 0.0, "end_sec": 1.6}},
                    {"id": "pkg", "op": "deliver", "input": "$cut.output", "output": "$vars.final", "params": {"target": "web", "vcodec": "h264"}},
                    {"id": "qa", "op": "verify_edit", "params": {"after": "$pkg.output", "expect_lufs": -14.0, "lufs_tol": 4.0}},
                ],
            }, f)
        wf_dry = json.loads(run_cmd([XUM, "workflow", wf_json_path, "--dry-run", "--json"], label="6a-wf-dry").stdout)
        assert wf_dry["dry_run"] is True and wf_dry["steps_total"] == 3 and not os.path.exists(wf_out), wf_dry
        wf_run = run_cmd([XUM, "workflow", wf_json_path, "--checkpoint", wf_cp_path, "--progress", "ndjson", "--json"], label="6b-wf-run")
        wf_res = json.loads(wf_run.stdout)
        assert wf_res["ok"] is True and wf_res["steps_completed"] == 3 and os.path.exists(wf_out), wf_res
        assert '"event":"progress"' in wf_run.stderr, wf_run.stderr
        ffmpeg_decode_check(wf_out)
        wf_res2 = json.loads(run_cmd([XUM, "workflow", wf_json_path, "--checkpoint", wf_cp_path, "--json"], label="6c-wf-resume").stdout)
        assert wf_res2["steps_skipped"] == 3, wf_res2
        passed += 1

        # Group 7: FFmpeg -> Workflow bridge
        emitted_out = os.path.join(tmp, "emitted.mp4")
        p_emit = run_cmd([XUM, "--ffmpeg", "-i", clip_a, "-t", "1.2", "-vf", "scale=320:-2", emitted_out, "--emit-workflow"], label="7a-emit-wf")
        emitted_json = json.loads(p_emit.stdout)
        assert emitted_json["steps"][0]["op"] == "ffmpeg", emitted_json
        p_wf_pipe = run_cmd([XUM, "workflow", "-", "--json"], input_text=p_emit.stdout, label="7b-pipe-wf")
        assert json.loads(p_wf_pipe.stdout)["ok"] is True
        ffmpeg_decode_check(emitted_out)
        passed += 1

        # Group 8: Closed-loop QA auto-repair (`xum verify-edit --auto-fix`)
        v_pre = run_cmd([XUM, "verify-edit", "--after", quiet_clip, "--expect-lufs", "-14.0", "--lufs-tol", "2.0", "--json"], expect_rc=1, label="8a-verify-fail")
        vj_pre = json.loads(v_pre.stdout)
        assert vj_pre["verdict"] == "RETRY" and len(vj_pre["repair_actions"]) >= 1, vj_pre
        repaired = os.path.join(tmp, "repaired.mp4")
        v_fix = json.loads(run_cmd([XUM, "verify-edit", "--after", quiet_clip, "--expect-lufs", "-14.0", "--lufs-tol", "2.5", "--auto-fix", "--out", repaired, "--json"], label="8b-verify-autofix").stdout)
        assert v_fix["verdict"] == "PASS" and v_fix["rounds_executed"] >= 1 and v_fix["improved"] is True, v_fix
        ffmpeg_decode_check(repaired)
        passed += 1

        # Group 9: Layered Video Reader (`xum watch` overview + zoomed range + timestamped PNG)
        sheet_all = os.path.join(tmp, "sheet_all.png")
        sheet_zoom = os.path.join(tmp, "sheet_zoom.png")
        wt_all = json.loads(run_cmd([XUM, "watch", clip_long, "-o", sheet_all, "--cols", "3", "--rows", "2", "--sub", sub_srt, "--json"], label="9a-watch-all").stdout)
        assert os.path.exists(sheet_all) and len(wt_all["sheet"]["tiles"]) == 6 and len(wt_all["transcript_cues"]) == 2, wt_all
        wt_z = json.loads(run_cmd([XUM, "watch", clip_long, "-o", sheet_zoom, "--range", "1.5..3.5", "--cols", "2", "--rows", "2", "--json"], label="9b-watch-zoom").stdout)
        assert os.path.exists(sheet_zoom) and len(wt_z["sheet"]["tiles"]) == 4, wt_z
        assert wt_z["sheet"]["tiles"][0]["time_sec"] >= 1.4, wt_z["sheet"]["tiles"]
        passed += 1

        # Group 10: Cross-Modal Search (`xum find`) + EDL -> Timeline
        f_txt = json.loads(run_cmd([XUM, "find", clip_a, "--query", "zero copy", "--sub", sub_srt, "--json"], label="10a-find-query").stdout)
        assert f_txt["total_hits"] >= 1 and "zero copy" in f_txt["hits"][0]["label"].lower(), f_txt
        edl_path = os.path.join(tmp, "found_edl.json")
        f_sc = json.loads(run_cmd([XUM, "find", clip_long, "--event", "scene", "--export-edl", edl_path, "--json"], label="10b-find-scene-edl").stdout)
        assert f_sc["total_hits"] >= 1 and os.path.exists(edl_path), f_sc
        f_img = json.loads(run_cmd([XUM, "find", clip_long, "--ref-image", ref_png, "--threshold", "0.75", "--json"], label="10c-find-img").stdout)
        assert f_img["total_hits"] >= 1, f_img
        tl_out = os.path.join(tmp, "from_edl.mp4")
        run_cmd([XUM, "timeline", edl_path, "-o", tl_out, "--json"], label="10d-edl-timeline")
        ffmpeg_decode_check(tl_out)
        passed += 1

        # Group 11: Persistent Async Jobs
        jdir = os.path.join(tmp, "jobs_dir")
        sub_j = json.loads(run_cmd([XUM, "job", "submit", "--jobs-dir", jdir, "--json", "--", "probe", clip_a, "--json"], label="11a-job-submit").stdout)
        jid = sub_j["id"]
        wait_j = json.loads(run_cmd([XUM, "job", "wait", jid, "--jobs-dir", jdir, "--timeout", "30", "--json"], label="11b-job-wait").stdout)
        assert wait_j["status"] == "done" and wait_j["exit_code"] == 0, wait_j
        lst_j = json.loads(run_cmd([XUM, "job", "list", "--jobs-dir", jdir, "--json"], label="11c-job-list").stdout)
        assert any(r["id"] == jid for r in lst_j["jobs"]), lst_j
        logs_j = json.loads(run_cmd([XUM, "job", "logs", jid, "--jobs-dir", jdir, "--json"], label="11d-job-logs").stdout)
        assert "streams" in logs_j["logs"], logs_j
        # Test cancel on slow sleep-free probe/submit record
        sub_c = json.loads(run_cmd([XUM, "job", "submit", "--jobs-dir", jdir, "--json", "--", "version"], label="11e-job-submit2").stdout)
        can_j = json.loads(run_cmd([XUM, "job", "cancel", sub_c["id"], "--jobs-dir", jdir, "--json"], label="11f-job-cancel").stdout)
        assert can_j["status"] in ("cancelled", "done"), can_j
        passed += 1

        # Group 12: MCP 2.0 Agent Profile (Stdio Content-Length, Resources, Prompts, ImageContent, Streamable HTTP)
        def lsp_frame(obj):
            body = json.dumps(obj).encode("utf-8")
            return f"Content-Length: {len(body)}\r\n\r\n".encode("utf-8") + body

        reqs = b"".join([
            lsp_frame({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
            lsp_frame({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
            lsp_frame({"jsonrpc": "2.0", "id": 3, "method": "resources/list"}),
            lsp_frame({"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "xum://presets/deliver"}}),
            lsp_frame({"jsonrpc": "2.0", "id": 5, "method": "prompts/list"}),
            lsp_frame({"jsonrpc": "2.0", "id": 6, "method": "prompts/get", "params": {"name": "short_form_repurpose", "arguments": {"input": clip_a, "target": "shorts"}}}),
            lsp_frame({"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "xum_watch", "arguments": {"input": clip_a, "cols": 2, "rows": 2, "return_image": True}}}),
        ])
        mcp_proc = subprocess.run([XUM, "serve", "--mcp", "--profile", "agent"], input=reqs, cwd=ROOT, capture_output=True)
        assert mcp_proc.returncode == 0, mcp_proc.stderr.decode("utf-8", errors="replace")
        resps = [json.loads(line) for line in mcp_proc.stdout.decode("utf-8").splitlines() if line.strip()]
        assert len(resps) == 7, resps
        assert "resources" in resps[0]["result"]["capabilities"] and "prompts" in resps[0]["result"]["capabilities"], resps[0]
        agent_tool_names = {t["name"] for t in resps[1]["result"]["tools"]}
        assert "xum_ffmpeg" in agent_tool_names and "xum_workflow" in agent_tool_names and "xum_watch" in agent_tool_names, agent_tool_names
        assert len(resps[2]["result"]["resources"]) >= 5, resps[2]
        assert "douyin" in resps[3]["result"]["contents"][0]["text"], resps[3]
        assert len(resps[4]["result"]["prompts"]) >= 4, resps[4]
        assert len(resps[5]["result"]["messages"]) >= 1, resps[5]
        watch_content = resps[6]["result"]["content"]
        assert len(watch_content) == 2 and watch_content[1]["type"] == "image" and watch_content[1]["mimeType"] == "image/png", watch_content
        png_raw = base64.b64decode(watch_content[1]["data"])
        assert png_raw[:8] == b"\x89PNG\r\n\x1a\n", png_raw[:16]

        # Live Streamable HTTP MCP test
        port = free_port()
        http_proc = subprocess.Popen(
            [XUM, "serve", "--mcp-http", f"127.0.0.1:{port}", "--profile", "agent"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            for _ in range(30):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=0.5) as r:
                        if r.status == 200:
                            break
                except Exception:
                    time.sleep(0.1)
            payload = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "tools/list"}).encode("utf-8")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp", data=payload,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                assert r.status == 200
                body = json.loads(r.read().decode("utf-8"))
                assert any(t["name"] == "xum_workflow" for t in body["result"]["tools"]), body
        finally:
            http_proc.terminate()
            http_proc.wait(timeout=5)
        passed += 1

        # Group 13: Smart Multimodal Watch (`xum watch --smart`)
        smart_png = os.path.join(tmp, "sheet_smart.png")
        wt_smart = json.loads(run_cmd([XUM, "watch", clip_long, "-o", smart_png, "--cols", "2", "--rows", "2", "--smart", "--max-tiles", "4", "--sub", sub_srt, "--json"], label="13-watch-smart").stdout)
        assert wt_smart.get("sampling_mode") == "smart", wt_smart
        assert os.path.exists(smart_png) and len(wt_smart["sheet"]["tiles"]) == 4, wt_smart
        passed += 1

        # Group 14: MCP 2.0 HTTP SSE Progress + Warm Health + Cancelled + xum_ffprobe
        port2 = free_port()
        http_proc2 = subprocess.Popen(
            [XUM, "serve", "--mcp-http", f"127.0.0.1:{port2}", "--profile", "agent"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            health_json = None
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port2}/health", timeout=0.5) as r:
                        if r.status == 200:
                            health_json = json.loads(r.read().decode("utf-8"))
                            break
                except Exception:
                    time.sleep(0.1)
            assert health_json and health_json.get("warm_runtime") is True, health_json

            sse_payload = json.dumps({
                "jsonrpc": "2.0", "id": 101, "method": "tools/call",
                "params": {
                    "_meta": {"progressToken": "tok-101"},
                    "name": "xum_ffprobe",
                    "arguments": {"input": clip_a, "select_streams": "v:0"},
                },
            }).encode("utf-8")
            sse_req = urllib.request.Request(
                f"http://127.0.0.1:{port2}/mcp", data=sse_payload,
                headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
                method="POST",
            )
            with urllib.request.urlopen(sse_req, timeout=5) as r:
                assert r.status == 200 and "text/event-stream" in r.headers.get("Content-Type", "")
                sse_raw = r.read().decode("utf-8")
                assert "notifications/progress" in sse_raw and "tok-101" in sse_raw, sse_raw
                data_lines = [ln[5:].strip() for ln in sse_raw.splitlines() if ln.startswith("data:")]
                final_msg = json.loads(data_lines[-1])
                assert final_msg["id"] == 101 and "640" in final_msg["result"]["content"][0]["text"], final_msg

            can_payload = json.dumps({
                "jsonrpc": "2.0", "method": "notifications/cancelled",
                "params": {"requestId": 101, "reason": "agent abort"},
            }).encode("utf-8")
            can_req = urllib.request.Request(
                f"http://127.0.0.1:{port2}/mcp", data=can_payload,
                headers={"Content-Type": "application/json"}, method="POST",
            )
            with urllib.request.urlopen(can_req, timeout=5) as r:
                assert r.status == 202

            # Warm HTTP xum_watch cache check (JSON + return_image)
            cdir_mcp = os.path.join(tmp, "mcp_watch_cache")
            w_payload = json.dumps({
                "jsonrpc": "2.0", "id": 102, "method": "tools/call",
                "params": {
                    "name": "xum_watch",
                    "arguments": {"input": clip_a, "cols": 2, "rows": 2, "smart": True, "max_tiles": 4, "return_image": True, "cache_dir": cdir_mcp},
                },
            }).encode("utf-8")
            t0 = time.perf_counter()
            w_req1 = urllib.request.Request(f"http://127.0.0.1:{port2}/mcp", data=w_payload, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(w_req1, timeout=15) as r:
                w1 = json.loads(r.read().decode("utf-8"))["result"]["content"]
            dt_w1 = (time.perf_counter() - t0) * 1000.0
            t0 = time.perf_counter()
            w_req2 = urllib.request.Request(f"http://127.0.0.1:{port2}/mcp", data=w_payload, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(w_req2, timeout=15) as r:
                w2 = json.loads(r.read().decode("utf-8"))["result"]["content"]
            dt_w2 = (time.perf_counter() - t0) * 1000.0
            assert len(w1) == 2 and len(w2) == 2 and w2[1]["type"] == "image" and w2[0]["text"] == w1[0]["text"], (w1, w2)
            assert base64.b64decode(w2[1]["data"])[:8] == b"\x89PNG\r\n\x1a\n"
            assert dt_w2 < dt_w1 or dt_w2 < 10.0, f"Expected cached xum_watch faster ({dt_w2:.2f}ms vs {dt_w1:.2f}ms)"
            assert os.path.exists(cdir_mcp), "Expected watch cache dir"

            # Verify HTTP/1.1 Keep-Alive persistent connection reuse (5 requests on 1 TCP conn)
            import http.client
            hc = http.client.HTTPConnection("127.0.0.1", port2, timeout=5)
            ka_times = []
            for k_i in range(5):
                t0 = time.perf_counter()
                hc.request("POST", "/mcp", body=w_payload, headers={"Content-Type": "application/json"})
                hr = hc.getresponse()
                hbody = hr.read().decode("utf-8")
                ka_times.append((time.perf_counter() - t0) * 1000.0)
                assert hr.status == 200 and hr.getheader("Connection", "").lower() == "keep-alive", (hr.status, hr.getheaders())
                kj = json.loads(hbody)["result"]["content"]
                assert len(kj) == 2 and kj[1]["data"] == w2[1]["data"]
            hc.close()

            # Verify concurrent idle Keep-Alive does NOT starve a second client
            s1 = socket.create_connection(("127.0.0.1", port2), timeout=2.0)
            s1.sendall(b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n")
            r1 = s1.recv(4096)
            assert b"200 OK" in r1, r1
            # Keep s1 open & idle while s2 performs /health and /mcp POST
            hc2 = http.client.HTTPConnection("127.0.0.1", port2, timeout=2.0)
            hc2.request("GET", "/health", headers={"Connection": "close"})
            r2 = hc2.getresponse()
            assert r2.status == 200 and json.loads(r2.read().decode("utf-8"))["warm_runtime"] is True
            hc2.close()
            hc3 = http.client.HTTPConnection("127.0.0.1", port2, timeout=2.0)
            hc3.request("POST", "/mcp", body=w_payload, headers={"Content-Type": "application/json", "Connection": "close"})
            r3 = hc3.getresponse()
            assert r3.status == 200 and len(json.loads(r3.read().decode("utf-8"))["result"]["content"]) == 2
            hc3.close()
            s1.close()

            # Verify HTTP/1.1 Pipelining (2 requests in 1 TCP write)
            sp = socket.create_connection(("127.0.0.1", port2), timeout=2.0)
            sp.settimeout(2.0)
            sp.sendall(
                b"GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n"
                b"GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
            )
            pipe_chunks = []
            while True:
                chunk = sp.recv(4096)
                if not chunk:
                    break
                pipe_chunks.append(chunk)
            sp.close()
            pipe_resp = b"".join(pipe_chunks).decode("utf-8", errors="replace")
            assert pipe_resp.count("HTTP/1.1 200 OK") == 2, pipe_resp
        finally:
            http_proc2.terminate()
            http_proc2.wait(timeout=5)
        passed += 1

        # Group 15: Phase AM Security & Spec Conformance
        import http.client
        import shutil

        sb15 = os.path.join(tmp, "sb15")
        os.makedirs(sb15, exist_ok=True)
        sb15_clip = os.path.join(sb15, "in.mp4")
        shutil.copyfile(clip_a, sb15_clip)
        esc_link = os.path.join(sb15, "escape_link.mp4")
        os.symlink(clip_a, esc_link)
        sb15_out = os.path.join(sb15, "out.mp4")

        # 15a: Symlink sandbox escape blocked in watch & --ffmpeg
        p_sym_w = run_cmd([XUM, "watch", "--sandbox-dir", sb15, esc_link, "--json"], expect_rc=None, label="15a-sym-watch")
        assert p_sym_w.returncode != 0, (p_sym_w.stdout, p_sym_w.stderr)
        p_sym_f = run_cmd([XUM, "--ffmpeg", "--sandbox-dir", sb15, "-i", esc_link, sb15_out], expect_rc=None, label="15a-sym-ffmpeg")
        assert p_sym_f.returncode != 0 and not os.path.exists(sb15_out), (p_sym_f.stdout, p_sym_f.stderr)

        # 15b: job_id path traversal blocked in xum job logs / cancel
        jdir15 = os.path.join(tmp, "jobs15")
        os.makedirs(jdir15, exist_ok=True)
        p_jl = run_cmd([XUM, "job", "logs", "--jobs-dir", jdir15, "../../../../etc/passwd", "--json"], expect_rc=None, label="15b-job-logs-trav")
        assert p_jl.returncode != 0, (p_jl.stdout, p_jl.stderr)
        p_jc = run_cmd([XUM, "job", "cancel", "--jobs-dir", jdir15, "../../bad", "--json"], expect_rc=None, label="15b-job-cancel-trav")
        assert p_jc.returncode != 0, (p_jc.stdout, p_jc.stderr)

        # 15c: cmd_watch invalid numeric --json envelope & --sub sandbox check
        p_bad_cols = run_cmd([XUM, "watch", "--json", "--cols", "abc", clip_a], expect_rc=None, label="15c-watch-bad-cols")
        assert p_bad_cols.returncode == 2, (p_bad_cols.returncode, p_bad_cols.stdout, p_bad_cols.stderr)
        bad_cols_j = json.loads((p_bad_cols.stdout or p_bad_cols.stderr).strip())
        assert bad_cols_j.get("ok") is False, bad_cols_j
        p_bad_sub = run_cmd([XUM, "watch", "--sandbox-dir", sb15, "--sub", sub_srt, sb15_clip, "--json"], expect_rc=None, label="15c-watch-sub-sb")
        assert p_bad_sub.returncode != 0, (p_bad_sub.stdout, p_bad_sub.stderr)

        # 15d: Workflow depends_on DAG sort, $vars.base.mp4, cycle rejection & max_duration_sec budget
        wf15_dag_path = os.path.join(tmp, "wf15_dag.json")
        with open(wf15_dag_path, "w", encoding="utf-8") as wf_f:
            json.dump({
                "name": "wf15-dag",
                "vars": {"dir": sb15, "base": "out_dag"},
                "steps": [
                    {"id": "s2", "op": "probe", "depends_on": ["s1"], "input": "$s1.output"},
                    {"id": "s1", "op": "ffmpeg", "args": ["-i", sb15_clip, "$vars.dir/$vars.base.mp4"]},
                ],
            }, wf_f)
        dag_rep = json.loads(run_cmd([XUM, "workflow", wf15_dag_path, "--dry-run", "--json"], label="15d-wf-dag").stdout)
        assert dag_rep.get("ok") is True and [s["id"] for s in dag_rep["steps"]] == ["s1", "s2"], dag_rep
        assert dag_rep["steps"][0]["output_path"] == os.path.join(sb15, "out_dag.mp4"), dag_rep

        wf15_cyc_path = os.path.join(tmp, "wf15_cyc.json")
        with open(wf15_cyc_path, "w", encoding="utf-8") as wf_f:
            json.dump({
                "steps": [
                    {"id": "a", "op": "probe", "depends_on": ["b"], "input": clip_a},
                    {"id": "b", "op": "probe", "depends_on": ["a"], "input": clip_a},
                ],
            }, wf_f)
        p_cyc = run_cmd([XUM, "workflow", wf15_cyc_path, "--dry-run", "--json"], expect_rc=None, label="15d-wf-cyc")
        assert p_cyc.returncode != 0, (p_cyc.stdout, p_cyc.stderr)

        wf15_dur_path = os.path.join(tmp, "wf15_dur.json")
        with open(wf15_dur_path, "w", encoding="utf-8") as wf_f:
            json.dump({
                "guard": {"max_duration_sec": 0.1},
                "steps": [
                    {"id": "tx", "op": "ffmpeg", "args": ["-i", sb15_clip, "-c", "copy", os.path.join(sb15, "budget_out.mp4")]},
                ],
            }, wf_f)
        p_dur = run_cmd([XUM, "workflow", wf15_dur_path, "--json"], expect_rc=None, label="15d-wf-budget")
        assert p_dur.returncode != 0 and "E_BUDGET_EXCEEDED" in (p_dur.stdout + p_dur.stderr), (p_dur.stdout, p_dur.stderr)

        # 15e: HTTP MCP Origin/CORS, DELETE /mcp, smuggling/framing rejection, notifications, xum_ffmpeg guard, xum_workflow vars, xum_digest return_image
        port3 = free_port()
        http_proc3 = subprocess.Popen(
            [XUM, "serve", "--mcp-http", f"127.0.0.1:{port3}", "--profile", "agent"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            ready3 = False
            for _ in range(40):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port3}/health", timeout=0.5) as r:
                        if r.status == 200:
                            ready3 = True
                            break
                except Exception:
                    time.sleep(0.1)
            assert ready3, "15e HTTP MCP server did not start"

            # Non-loopback Origin rejected 403
            hc_evil = http.client.HTTPConnection("127.0.0.1", port3, timeout=3)
            hc_evil.request("POST", "/mcp", body=b"{}", headers={"Content-Type": "application/json", "Origin": "https://evil.example"})
            r_evil = hc_evil.getresponse()
            r_evil.read()
            assert r_evil.status == 403 and r_evil.getheader("Access-Control-Allow-Origin") is None, (r_evil.status, r_evil.getheaders())
            hc_evil.close()

            # No Origin -> 200 without ACAO: *
            hc_no = http.client.HTTPConnection("127.0.0.1", port3, timeout=3)
            hc_no.request("GET", "/health")
            r_no = hc_no.getresponse()
            r_no.read()
            assert r_no.status == 200 and r_no.getheader("Access-Control-Allow-Origin") is None, (r_no.status, r_no.getheaders())
            hc_no.close()

            # Valid loopback Origin -> reflected + Vary: Origin
            hc_ok = http.client.HTTPConnection("127.0.0.1", port3, timeout=3)
            hc_ok.request("GET", "/health", headers={"Origin": "http://localhost:3000"})
            r_ok = hc_ok.getresponse()
            r_ok.read()
            assert r_ok.status == 200 and r_ok.getheader("Access-Control-Allow-Origin") == "http://localhost:3000", r_ok.getheaders()
            assert "Origin" in (r_ok.getheader("Vary") or ""), r_ok.getheaders()
            hc_ok.close()

            # DELETE /mcp -> 204
            hc_del = http.client.HTTPConnection("127.0.0.1", port3, timeout=3)
            hc_del.request("DELETE", "/mcp")
            r_del = hc_del.getresponse()
            r_del.read()
            assert r_del.status == 204, r_del.status
            hc_del.close()

            # Transfer-Encoding: chunked and malformed Content-Length rejected 400
            for raw_bad in [
                b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
                b"POST /mcp HTTP/1.1\r\nHost: localhost\r\nContent-Length: abc\r\n\r\n{}",
            ]:
                sb_sock = socket.create_connection(("127.0.0.1", port3), timeout=3)
                sb_sock.sendall(raw_bad)
                sb_resp = sb_sock.recv(4096)
                sb_sock.close()
                assert b"400 Bad Request" in sb_resp, sb_resp

            # Notification without id -> 202 empty body; invalid JSON-RPC [] -> -32600
            hc_api = http.client.HTTPConnection("127.0.0.1", port3, timeout=10)
            hc_api.request("POST", "/mcp", body=json.dumps({"jsonrpc": "2.0", "method": "ping"}).encode("utf-8"), headers={"Content-Type": "application/json"})
            r_not = hc_api.getresponse()
            not_body = r_not.read()
            assert r_not.status == 202 and not_body == b"", (r_not.status, not_body)

            hc_api.request("POST", "/mcp", body=b"[]", headers={"Content-Type": "application/json"})
            r_arr = hc_api.getresponse()
            arr_j = json.loads(r_arr.read().decode("utf-8"))
            assert arr_j["error"]["code"] == -32600, arr_j

            # xum_ffmpeg sandbox guard enforced
            ff_req = json.dumps({
                "jsonrpc": "2.0", "id": 151, "method": "tools/call",
                "params": {"name": "xum_ffmpeg", "arguments": {"args": ["-i", clip_a, os.path.join(sb15, "should_fail.mp4")], "sandbox_dir": sb15, "dry_run": True}},
            }).encode("utf-8")
            hc_api.request("POST", "/mcp", body=ff_req, headers={"Content-Type": "application/json"})
            r_ff = hc_api.getresponse()
            ff_j = json.loads(r_ff.read().decode("utf-8"))
            assert "error" in ff_j, ff_j

            # xum_workflow runtime vars override
            wf_mcp_req = json.dumps({
                "jsonrpc": "2.0", "id": 152, "method": "tools/call",
                "params": {
                    "name": "xum_workflow",
                    "arguments": {
                        "spec_json": {"vars": {"tag": "orig"}, "steps": [{"id": "s1", "op": "ffmpeg", "args": ["-i", sb15_clip, os.path.join(sb15, "v_$vars.tag.mp4")]}]},
                        "vars": {"tag": "v99"},
                        "dry_run": True,
                    },
                },
            }).encode("utf-8")
            hc_api.request("POST", "/mcp", body=wf_mcp_req, headers={"Content-Type": "application/json"})
            r_wm = hc_api.getresponse()
            wm_j = json.loads(json.loads(r_wm.read().decode("utf-8"))["result"]["content"][0]["text"])
            assert "v_v99.mp4" in wm_j["steps"][0]["output_path"], wm_j

            # xum_digest return_image without contact_sheet returns text + PNG ImageContent
            dig_req = json.dumps({
                "jsonrpc": "2.0", "id": 153, "method": "tools/call",
                "params": {"name": "xum_digest", "arguments": {"input": clip_a, "return_image": True}},
            }).encode("utf-8")
            hc_api.request("POST", "/mcp", body=dig_req, headers={"Content-Type": "application/json"})
            r_dig = hc_api.getresponse()
            dig_cont = json.loads(r_dig.read().decode("utf-8"))["result"]["content"]
            assert len(dig_cont) == 2 and dig_cont[1]["type"] == "image", dig_cont
            assert base64.b64decode(dig_cont[1]["data"])[:8] == b"\x89PNG\r\n\x1a\n"
            hc_api.close()
        finally:
            http_proc3.terminate()
            http_proc3.wait(timeout=5)
        passed += 1

    print(f"agent verify suite passed: {passed}/15 groups")


if __name__ == "__main__":
    main()
