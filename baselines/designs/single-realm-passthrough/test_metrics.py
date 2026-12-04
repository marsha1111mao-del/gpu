"""Offline checks of evidence admission and role ordering."""
import unittest

from metrics import KNOWN_FAILURE, parse_case


def sample():
    validation = 'Validation: Success\n'*26 + KNOWN_FAILURE + '\n' + 'Validation: Unknown\n'*6
    log = ('GL_RENDERER: Mali-G610 (Panfrost)\nSurface Size: 1280x720\n'
           'glmark2 Score: 12\nGLMARK_HOT_BATCH wall_ns=1800000000\n'
           'GLMARK_SCENE_ACCOUNTING index=1 scene=terrain frames=12 elapsed_ns=1000000000 clock_resolution_us=1\n'
           'GLMARK_CONTROL_RESULT=PASS\n')
    return ('SR_READY role=1 pid=42 warmup=0 iterations=1\n'
            'SR_READY role=0 pid=41 warmup=0 iterations=1\nSR_RELEASE_NS=3000000000\n'
            'SR_TIMING role=0 spawn_ns=1000000000 done_ns=5000000000\n'
            'SR_TIMING role=1 spawn_ns=2000000000 done_ns=6000000000\n' + ''.join(
        f'SR_WORKER_EXIT role={role} rc=0\nSR_LOG_BEGIN prepare {role}\n{validation}\nSR_LOG_END prepare {role}\n'
        f'SR_LOG_BEGIN measure {role}\n{log}\nSR_LOG_END measure {role}\n' for role in range(2)))


class TestGraphics(unittest.TestCase):
    cases = ['G01-qual', 'G01-qual']

    def test_ready_order_does_not_change_roles(self):
        result = parse_case(sample(), self.cases)
        self.assertEqual([row['pid'] for row in result['workers']], [41, 42])
        self.assertEqual(result['hot_wall_ns'], 3_000_000_000)
        self.assertEqual(result['cold_wall_ns'], 5_000_000_000)
        self.assertEqual(result['aggregate_frames_per_second'], 8)

    def test_does_not_promote_failed_exit(self):
        with self.assertRaisesRegex(ValueError, 'exits'):
            parse_case(sample().replace('WORKER_EXIT role=1 rc=0', 'WORKER_EXIT role=1 rc=5'), self.cases)

    def test_does_not_allow_fallback(self):
        with self.assertRaises(ValueError):
            parse_case(sample().replace('Mali-G610 (Panfrost)', 'llvmpipe'), self.cases)

    def test_does_not_admit_qualification_as_formal(self):
        with self.assertRaisesRegex(ValueError, 'scene counters'):
            parse_case(sample(), ['G01-720', 'G01-720'])


if __name__ == '__main__':
    unittest.main()
