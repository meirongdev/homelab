#!/usr/bin/env python3
"""从 tailnet 里的机器（mbpm5 / phone）调 Studio 的 LTX-2.5 文生视频，封装成 mp4。

mlx-serve 的 /v1/video/generations 回的是未封装的 rgb8 帧 + PCM（JSON + base64），没有 mp4；这里取回来用 ffmpeg 封装。
key 从 stdin 读（不进 argv——Tetragon 会把 argv 送进 Loki），Studio 上的 key 是本机随机值，不在 Vault：

  ssh matthew@100.98.220.75 'cat ~/.mlx-serve/api-key' | python3 -I ltx_client.py out.mp4 \\
      --prompt "A red fox walks through a snowy pine forest at dawn" --width 1280 --height 704 --frames 121

--frames 建议取 8k+1（25 / 49 / 97 / 121，只实测过 25 与 121）。1280×704、121 帧约 2–2.5 分钟、整包约 440MB；512×320、25 帧约 20 秒。
需要本机有 ffmpeg。只有 mbpm5 / phone 够得着 Studio:11234（ACL）；不进 LiteLLM 网关（Cloudflare 100s 与体积都过不去）。
"""
import argparse, base64, json, os, subprocess, sys, tempfile, time, urllib.request

ap = argparse.ArgumentParser()
ap.add_argument("out", help="输出的 mp4 路径")
ap.add_argument("--prompt", default="A red fox walks through a snowy pine forest at dawn, soft light, gentle camera push-in.")
ap.add_argument("--width", type=int, default=1280)
ap.add_argument("--height", type=int, default=704)
ap.add_argument("--frames", type=int, default=121)
ap.add_argument("--seed", type=int, default=7)
ap.add_argument("--host", default="100.98.220.75:11234", help="Studio 的 tailnet 地址:端口")
a = ap.parse_args()

key = sys.stdin.read().strip()
if not key:
    sys.exit("stdin 里没有 key（见文件头的 ssh 管道写法）")

body = {"model": "ddalcu/LTX-2.5-MLX-Serve-4bit", "prompt": a.prompt, "width": a.width, "height": a.height,
        "num_frames": a.frames, "seed": a.seed}
req = urllib.request.Request(f"http://{a.host}/v1/video/generations", data=json.dumps(body).encode(),
                             headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
t0 = time.time()
with urllib.request.urlopen(req, timeout=3600) as r:
    d = json.loads(r.read())
print(f"{d['frames']} 帧 {d['width']}x{d['height']} @{d['fps']}fps，服务端 + 传输共 {time.time() - t0:.0f}s", file=sys.stderr)

with tempfile.TemporaryDirectory() as tmp:
    rgb, pcm = os.path.join(tmp, "v.rgb"), os.path.join(tmp, "a.pcm")
    open(rgb, "wb").write(base64.b64decode(d["data"]))
    open(pcm, "wb").write(base64.b64decode(d["audio_data"]))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "rawvideo", "-pix_fmt", "rgb24", "-video_size", f"{d['width']}x{d['height']}", "-framerate", str(d["fps"]), "-i", rgb,
                    "-f", "s16le", "-ar", str(d["audio_sample_rate"]), "-ac", str(d["audio_channels"]), "-i", pcm,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", a.out], check=True)
print(a.out)
