import os

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description() -> LaunchDescription:
    pkg_share = get_package_share_directory("cbt_robot_bridge")
    params_file = os.path.join(pkg_share, "config", "bridge_params.yaml")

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
