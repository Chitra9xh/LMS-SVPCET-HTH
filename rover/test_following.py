"""Run from the repository root with: python -m unittest discover -s rover"""

import unittest

import following
from following import NoTarget, TargetFollower
from vision import MAX_OBSERVATION_AGE_S, Detection, Observation


def cow(centre, width=100, height=100):
    """Build a cow box. centre is the horizontal position in pixels."""
    return Detection(centre - width / 2, 200, centre + width / 2, 200 + height, 0.9)


def seen(captured_at, *cows, width=640):
    return Observation(captured_at, captured_at, width, 480, cows)


class ChooseTargetTest(unittest.TestCase):
    def test_chooses_the_cow_nearest_the_centre(self):
        cows = cow(120), cow(340), cow(600)
        self.assertEqual(following.choose_target(seen(1, *cows)), cows[1])

    def test_rejects_missing_distant_and_unclear_targets(self):
        for cows in ((), (cow(60),), (cow(270), cow(370)), (cow(320), cow(380))):
            with self.assertRaises(NoTarget):
                TargetFollower(seen(1, *cows))


class FollowTest(unittest.TestCase):
    def test_slows_down_and_holds_near_the_cow(self):
        speeds = [
            TargetFollower(seen(1, cow(320, width=size))).update(
                seen(1.1, cow(320, width=size))
            )
            for size in (64, 320, 384, 600)
        ]
        self.assertEqual(speeds[0], (following.MAX_SPEED,) * 2)
        self.assertAlmostEqual(speeds[1][0], 0.15)
        self.assertEqual(speeds[2:], [(0, 0), (0, 0)])

    def test_only_drives_straight_by_default(self):
        left, right = TargetFollower(seen(1, cow(400))).update(seen(1.1, cow(410)))
        self.assertEqual(left, right)
        self.assertGreater(left, 0)

    def test_steering_is_bounded_and_never_reverses(self):
        for centre in range(200, 441, 20):
            for limit in (0.1, 1):
                start = seen(1, cow(centre))
                left, right = TargetFollower(start, limit).update(start)
                slower, faster = sorted((left, right))
                self.assertEqual(faster, following.MAX_SPEED)
                self.assertGreaterEqual(slower, faster * (1 - limit))
                if centre != 320:
                    self.assertEqual(left > right, centre > 320)
        for limit in (-0.1, 1.1, float("nan")):
            with self.assertRaises(ValueError):
                TargetFollower(seen(1, cow(320)), limit)

    def test_tracks_the_same_cow_when_another_is_nearer_the_centre(self):
        follower = TargetFollower(seen(1, cow(320, width=200)), max_steer=1)
        for step in range(1, 6):
            speeds = follower.update(
                seen(1 + step / 10, cow(320 + 20 * step, width=200), cow(150))
            )
        self.assertGreater(speeds[0], speeds[1])
        with self.assertRaises(NoTarget):
            follower.update(seen(1.6, cow(320)))

    def test_loss_is_final(self):
        losses = {
            "missing": seen(1.1),
            "replaced by a distant cow": seen(1.1, cow(480)),
            "two matches": seen(1.1, cow(310), cow(330)),
            "older image": seen(0.9, cow(320)),
            "late image": seen(1 + MAX_OBSERVATION_AGE_S + 0.01, cow(320)),
            "changed size": seen(1.1, cow(320), width=800),
        }
        for name, observation in losses.items():
            with self.subTest(name):
                follower = TargetFollower(seen(1, cow(320)))
                with self.assertRaises(NoTarget):
                    follower.update(observation)
                with self.assertRaises(NoTarget):
                    follower.update(seen(1.2, cow(320)))

    def test_stops_when_the_target_leaves_the_centre(self):
        follower = TargetFollower(seen(1, cow(430)))
        with self.assertRaises(NoTarget):
            follower.update(seen(1.1, cow(460)))

    def test_repeated_observation_keeps_the_speed(self):
        first = seen(1, cow(320))
        follower = TargetFollower(first)
        self.assertEqual(follower.update(first), follower.update(first))


if __name__ == "__main__":
    unittest.main()
