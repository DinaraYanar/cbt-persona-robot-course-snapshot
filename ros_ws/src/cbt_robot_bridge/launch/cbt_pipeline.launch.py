"""The full CBT persona pipeline as ROS 2 nodes, on a test copy (eight nodes, config/pipeline_params.yaml).

    ros2 launch cbt_robot_bridge cbt_pipeline.launch.py
    ros2 launch cbt_robot_bridge cbt_pipeline.launch.py conversation_id:=P901-S2-B-EN-GUI-F-CL-V
    ros2 launch cbt_robot_bridge cbt_pipeline.launch.py play_audio:=true headless:=false   # sound and a face window

Then send turns with `ros2 run cbt_robot_bridge demo_feed "..."` or
`ros2 topic pub --once /user/text_input std_msgs/msg/String "{data: '...'}"`. See README.md.
The pilot on the server is a different launch file (cbt_pilot.launch.py) and is not touched by this one.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, OpaqueFunction
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node

NODES = (
    "audio_capture_stt_node",
    "safety_filter_node",
    "cbt_persona_llm_node",
    "tts_synthesis_node",
    "avatar_display_node",
    "avatar_movement_node",
    "session_memory_node",
    "session_logger_node",
)


def _nodes(context, *args, **kwargs):
    pkg_share = get_package_share_directory("cbt_robot_bridge")
    params_file = os.path.join(pkg_share, "config", "pipeline_params.yaml")
    overrides = {}
    for name in ("conversation_id", "data_dir", "play_audio", "headless"):
        value = LaunchConfiguration(name).perform(context).strip()
        if value:  # empty: the value of pipeline_params.yaml
            overrides[name] = value.lower() == "true" if name in ("play_audio", "headless") else value
    return [
        Node(
            package="cbt_robot_bridge",
            executable=name,
            name=name,
            parameters=[params_file, overrides] if overrides else [params_file],
            output="screen",
            emulate_tty=True,
        )
        for name in NODES
    ]


def generate_launch_description() -> LaunchDescription:
    return LaunchDescription(
        [
            DeclareLaunchArgument("conversation_id", default_value="",
                                  description="a TEST conversation ID (P9xx); empty = pipeline_params.yaml"),
            DeclareLaunchArgument("data_dir", default_value="",
                                  description="the test data folder; empty = pipeline_params.yaml (<repo>/ros_ws/test_data)"),
            DeclareLaunchArgument("play_audio", default_value="",
                                  description="true: tts_synthesis_node plays each reply (pygame; WSLg sends it to Windows)"),
            DeclareLaunchArgument("headless", default_value="",
                                  description="false: avatar_display_node opens a window with the face (pygame, WSLg)"),
            OpaqueFunction(function=_nodes),
        ]
    )
