from motion_audit import audit
import unittest


class AuditTest(unittest.TestCase):
    def test_panel_precision_and_transitions(self):
        frame = bytes(160*80*3)
        near = bytes([7,3,7])+frame[3:]
        visible = bytes([8])+frame[1:]
        segments = [(0,1),(25,1),(26,1),(1,2),(4,2),(5,2)]
        frames = frame*3 + frame+visible + near+visible + visible+frame
        data, parts, report = audit(frames, segments)
        self.assertEqual(len(data), len(frame)*7)
        self.assertEqual(parts[-1]['b'], 7)
        self.assertEqual(report['idleFrames'], 4)
        self.assertEqual(report['actions'][0]['aliases'], [4])
        self.assertEqual(report['actions'][0]['peak'], 1)
        self.assertEqual([t['changedPixels'] for t in report['transitions']], [1,0,0,1])
        with self.assertRaises(ValueError):
            audit(frames[:-len(frame)], segments)


if __name__ == '__main__':
    unittest.main()
