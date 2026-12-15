"""Launch file for the server-authoritative CBT Persona ROS 2 robot flow.

Starts only:
- server_session_node (authenticated participant HTTP client -> ROS topics & voice playback)
- avatar_display_node (2D avatar renderer subscribed to /avatar/emotion_tag & /llm/response)

Standalone nodes (cbt_persona_llm_node, safety_filter_node, audio_capture_stt_node,
tts_synthesis_node, session_logger_node, and legacy bridge_node) are intentionally
NOT launched so no duplicate LLM/safety sessions or duplicate TTS playback occur.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_share = get_package_share_directory("cbt_robot_bridge")
    params_file = os.path.join(pkg_share, "config", "server_robot_params.yaml")

    return LaunchDescription(
        [
            Node(
                package="cbt_robot_bridge",
                executable="server_session_node",
                name="server_session_node",
                parameters=[params_file],
                output="screen",
            ),
            Node(
                package="cbt_robot_bridge",
                executable="avatar_display_node",
                name="avatar_display_node",
                parameters=[params_file],
                output="screen",
            ),
        ]
    )
