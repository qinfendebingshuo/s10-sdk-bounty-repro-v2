#include "s10_policy_runner.hpp"

#include <cmath>
#include <iostream>
#include <stdexcept>
#include <string>

int main(int argc, char* argv[]) {
    if (argc != 4) {
        return 2;
    }

    const float expected_kp = std::stof(argv[2]);
    const float expected_kd = std::stof(argv[3]);
    S10PolicyRunner runner("offline-benchmark", argv[1]);
    runner.OnEnter();

    const types::RobotBasicState state;
    const UserCommand command{};
    types::RobotAction action;
    for (int frame = 0; frame < 152; ++frame) {
        action = runner.getRobotAction(state, command);
    }

    for (int axis = 0; axis < 16; ++axis) {
        const bool wheel = axis % 4 == 3;
        const float kp = wheel ? 0.0f : expected_kp;
        const float kd = wheel ? 0.8f : expected_kd;
        if (std::abs(action.kp(axis) - kp) > 1e-5f ||
            std::abs(action.kd(axis) - kd) > 1e-5f ||
            !std::isfinite(action.goal_joint_pos(axis)) ||
            !std::isfinite(action.goal_joint_vel(axis))) {
            throw std::runtime_error("Offline 16-axis policy check failed");
        }
    }
    std::cout << "ONNX: 152 offline frames, all 16 final axis gains match "
              << action.kp(0) << ' ' << action.kd(0) << '\n';
}

