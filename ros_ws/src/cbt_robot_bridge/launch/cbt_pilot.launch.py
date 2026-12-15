"""The pilot on the server: bridge_node + avatar_node; avatar_node sets the face of every reply.

    ros2 launch cbt_robot_bridge cbt_pilot.launch.py

The site must run with CBT_FACE=robot. Nothing else of the session goes through ROS.
"""

import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_share = get_package_share_directory("cbt_robot_bridge")
    params_file = os.path.join(pkg_share, "config", "pilot_params.yaml")

    return LaunchDescription(
        [
            Node(
                package="cbt_robot_bridge",
                executable="bridge_node",
                name="bridge_node",
                parameters=[params_file],
                output="screen",
            ),
            Node(
                package="cbt_robot_bridge",
                executable="avatar_node",
                name="avatar_node",
                parameters=[params_file],
                output="screen",
            ),
        ]
    )
