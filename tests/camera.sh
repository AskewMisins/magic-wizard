#!/bin/bash
# On a TEST computer with Docker: a pretend camera (a cat that walks through the picture) on port 554, with the addresses a Tapo camera has.
# Login: camtest / p@ss#w&rd1.   camera.sh CAT_PICTURE | camera.sh stop
set -euo pipefail
systemd-detect-virt --vm -q || { echo "Only in a virtual machine: this is a test."; exit 1; }
[ "$1" = stop ] && { sudo docker rm -f camtest; exit; }
D="$HOME/camtest"; mkdir -p "$D"; cp "$1" "$D/cat.png"
cat > "$D/mediamtx.yml" <<'Y'
rtspAddress: :554
rtspTransports: [tcp]
rtmp: no
hls: no
webrtc: no
srt: no
authInternalUsers:
  - {user: any, pass: "", ips: ["127.0.0.1", "::1"], permissions: [{action: publish}, {action: read}]}
  - {user: camtest, pass: "p@ss#w&rd1", ips: [], permissions: [{action: read}]}
paths:
  stream1: {runOnInit: "ffmpeg -loglevel error -re -stream_loop -1 -i /cam/big.mp4 -c copy -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:554/stream1", runOnInitRestart: yes}
  stream2: {runOnInit: "ffmpeg -loglevel error -re -stream_loop -1 -i /cam/small.mp4 -c copy -f rtsp -rtsp_transport tcp rtsp://127.0.0.1:554/stream2", runOnInitRestart: yes}
Y
I=bluenviron/mediamtx:latest-ffmpeg
sudo docker pull -q "$I" >/dev/null
[ -f "$D/small.mp4" ] || sudo docker run --rm -v "$D:/cam" --entrypoint ffmpeg "$I" -loglevel error -y -f lavfi -i "color=c=0x667755:s=1280x720:r=10" -loop 1 -i /cam/cat.png \
  -filter_complex "[0][1]overlay=x='-450+80*t':y='150+20*sin(3*t)',split[a][b];[b]scale=640:360[c]" -map "[a]" -t 24 -c:v libx264 -preset veryfast -g 20 -pix_fmt yuv420p /cam/big.mp4 \
  -map "[c]" -t 24 -c:v libx264 -preset veryfast -g 20 -pix_fmt yuv420p /cam/small.mp4
sudo docker rm -f camtest >/dev/null 2>&1 || true
sudo docker run -d --name camtest --network host --memory 200m -v "$D:/cam:ro" -v "$D/mediamtx.yml:/mediamtx.yml:ro" "$I" >/dev/null
sleep 6; sudo docker logs --tail 6 camtest
