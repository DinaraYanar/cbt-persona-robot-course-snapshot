from glob import glob
import os
from setuptools import find_packages, setup

package_name = "cbt_robot_bridge"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        (os.path.join("share", package_name, "launch"), glob("launch/*.launch.py")),
        (os.path.join("share", package_name, "config"), glob("config/*.yaml")),
    ],
    install_requires=["setuptools"],
    zip_safe=True,
    maintainer="Mert Kadakal",
    maintainer_email="mert@example.com",
    description="ROS 2 bridge, avatar controller and the full CBT persona pipeline (test copy).",
    license="Private",
    entry_points={
        "console_scripts": [
            "bridge_node = cbt_robot_bridge.bridge_node:main",
            "avatar_node = cbt_robot_bridge.avatar_node:main",
            "server_session_node = cbt_robot_bridge.server_session_node:main",
            "audio_capture_stt_node = cbt_robot_bridge.audio_capture_stt_node:main",
            "safety_filter_node = cbt_robot_bridge.safety_filter_node:main",
            "cbt_persona_llm_node = cbt_robot_bridge.cbt_persona_llm_node:main",
            "tts_synthesis_node = cbt_robot_bridge.tts_synthesis_node:main",
            "avatar_display_node = cbt_robot_bridge.avatar_display_node:main",
            "session_logger_node = cbt_robot_bridge.session_logger_node:main",
            "avatar_movement_node = cbt_robot_bridge.avatar_movement_node:main",
            "session_memory_node = cbt_robot_bridge.session_memory_node:main",
            "demo_feed = cbt_robot_bridge.demo_feed:main",
        ],
    },
)
