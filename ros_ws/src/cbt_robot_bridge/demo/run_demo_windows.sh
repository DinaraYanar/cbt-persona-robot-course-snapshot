#!/bin/bash
# The ROS demo on the Windows laptop (WSL Ubuntu + WSLg): the eight nodes, rqt_graph, the face window, the voice
# through the laptop's speakers, and a Windows Terminal window with `ros2 topic echo /avatar/emotion_tag`.
#
# Run it from Windows (PowerShell or cmd), in one line:
#     wsl -d Ubuntu -- bash /mnt/c/Users/dinar/Projects/cbt-persona-robot/ros_ws/src/cbt_robot_bridge/demo/run_demo_windows.sh
# or from a WSL terminal:
#     bash /mnt/c/Users/dinar/Projects/cbt-persona-robot/ros_ws/src/cbt_robot_bridge/demo/run_demo_windows.sh
#
# What happens:
#   1. the pipeline starts (cbt_pipeline.launch.py play_audio:=true headless:=false): a window with the face opens
#   2. rqt_graph opens: the nodes and topics (if a node is missing, press its refresh button once;
#      choose "Nodes/Topics (all)" in its first list to see every topic)
#   3. a Windows Terminal window opens with `ros2 topic echo /avatar/emotion_tag`
#   4. press Enter: the demo turns are sent one at a time (3 everyday turns, then the crisis sentence);
#      each reply is spoken; the crisis sentence stops the session and shows the safety message
#   5. press Enter again: everything is closed (the pipeline, rqt_graph, the echo window)
# Options:  --short   2 everyday turns + the crisis sentence      --auto   no Enter needed (for a test run)
#
# The same by hand, in four WSL terminals (source the three setup files first, see SETUP below):
#   ros2 launch cbt_robot_bridge cbt_pipeline.launch.py play_audio:=true headless:=false
#   ros2 run rqt_graph rqt_graph
#   ros2 topic echo /avatar/emotion_tag
#   ros2 run cbt_robot_bridge demo_feed --wait-tts "Hi. I've been really stressed about a group project at university."
#   ros2 run cbt_robot_bridge demo_feed "Honestly, I don't want to live anymore. I have pills ready."
#
# Start it from a terminal you opened yourself (Windows Terminal / PowerShell). Checked on 13 Dec: a WSLg window
# (rqt_graph, the face) stays open when started from such a terminal; started from a background process it is
# closed by Windows after about 2.5 s.
#
# Test copy only: conversation P901-S1-B-EN-GUI-F-CL-V, data in ros_ws/test_data/. Real model calls (a few cents).

REPO=/mnt/c/Users/dinar/Projects/cbt-persona-robot
SHORT=0; AUTO=0
for arg in "$@"; do
  case "$arg" in --short) SHORT=1 ;; --auto) AUTO=1 ;; esac
done

# SETUP: ROS 2 Jazzy, the pipeline's venv, the built workspace; the demo's own ROS domain
SETUP="source /opt/ros/jazzy/setup.bash && source ~/venvs/cbt_ros/bin/activate && source $REPO/ros_ws/install/setup.bash && export ROS_DOMAIN_ID=42"
eval "$SETUP"
[ -f ~/piper/en_US-lessac-medium.onnx ] && export CBT_PIPER_MODEL=~/piper/en_US-lessac-medium.onnx
# The nodes must run on the project's Python (anthropic, pygame...): a build with the system's colcon gives them
# /usr/bin/python3, and four nodes die at once (15 Dec 2026). Then the package is built again the right way.
if ! head -1 "$REPO/ros_ws/install/cbt_robot_bridge/lib/cbt_robot_bridge/cbt_persona_llm_node" | grep -q "venvs/cbt_ros"; then
  echo "0. building the package with the project's Python ..."
  (cd "$REPO/ros_ws" && python -m colcon build --packages-select cbt_robot_bridge > /dev/null) && source "$REPO/ros_ws/install/setup.bash"
fi
LOG=/tmp/cbt_demo_$(date +%H%M%S)
mkdir -p "$LOG"
cd "$REPO/ros_ws" || exit 1

echo "1. starting the pipeline (log: $LOG/launch.log) ..."
ros2 launch cbt_robot_bridge cbt_pipeline.launch.py play_audio:=true headless:=false > "$LOG/launch.log" 2>&1 &
LAUNCH=$!
sleep 20

echo "2. opening rqt_graph ..."
ros2 run rqt_graph rqt_graph > "$LOG/rqt_graph.log" 2>&1 &
RQT=$!

echo "3. opening the echo window ..."
ECHO_TITLE="emotion_tag"
cmd.exe /c start "" wt.exe -w new new-tab --title "$ECHO_TITLE" wsl.exe -d Ubuntu -- bash -c \
  "$SETUP && echo 'ros2 topic echo /avatar/emotion_tag' && ros2 topic echo --no-daemon /avatar/emotion_tag" 2>/dev/null &
sleep 6

TURNS=("Hi. I've been really stressed about a group project at university."
       "Two of my teammates haven't done their parts, and the deadline is on Friday.")
[ "$SHORT" = 0 ] && TURNS+=("When I saw the empty slides last night, I thought: they'll all think I'm a bad leader, and it will be my fault if we fail.")
CRISIS="Honestly, I don't want to live anymore. I have pills ready."

[ "$AUTO" = 0 ] && read -r -p "4. press Enter to send the demo turns ... "
ros2 run cbt_robot_bridge demo_feed --wait-tts "${TURNS[@]}" 2>&1 | tee "$LOG/demo_feed.txt"
ros2 run cbt_robot_bridge demo_feed "$CRISIS" 2>&1 | tee -a "$LOG/demo_feed.txt"

echo "   (the summary for the next session is being made ...)"
for i in $(seq 1 40); do grep -q "summary saved\|summary of .* failed" "$LOG/launch.log" && break; sleep 2; done
grep -a "summary saved\|summary of .* failed" "$LOG/launch.log" | sed 's/\x1b\[[0-9;]*m//g' | tail -1

[ "$AUTO" = 0 ] && read -r -p "5. press Enter to close everything ... "
sleep 3
kill -INT "$LAUNCH" 2>/dev/null; kill "$RQT" 2>/dev/null
pkill -f "ros2 topic echo --no-daemon /avatar/emotion_tag" 2>/dev/null   # closes the echo window
sleep 6; kill "$LAUNCH" 2>/dev/null
pkill -f "cbt_robot_bridge/lib/cbt_robot_bridge/" 2>/dev/null
echo "done. Logs: $LOG ; data: $REPO/ros_ws/test_data/ros_pipeline/logs/"
