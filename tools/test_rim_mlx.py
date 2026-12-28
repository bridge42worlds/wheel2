"""Exercise the firmware's software I2C bus and MLX driver offline."""
import subprocess
import unittest

from test_bmi_dual import BUILD, EXE, ROOT, compiler


class SoftwareBus(unittest.TestCase):
    def test_mlx_transactions(self):
        BUILD.mkdir(exist_ok=True)
        output = BUILD / ("mlx-test" + EXE)
        sensors = "firmware/libraries/agent_sensors/src"
        subprocess.run([*compiler(), "-std=c++17", "-UNDEBUG", "-Itools/mlx_host",
                        "-I" + sensors, "tools/mlx_host/test.cpp", sensors + "/mlx90393.cpp",
                        "-o", str(output)], cwd=ROOT, check=True)
        subprocess.run([str(output)], cwd=ROOT, timeout=10, check=True)


if __name__ == "__main__":
    unittest.main()
