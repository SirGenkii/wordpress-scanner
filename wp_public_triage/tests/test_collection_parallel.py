"""Bounded concurrent subprocesses without live sockets or a shared Store."""
import multiprocessing
import os
import time
import unittest
from unittest.mock import patch

from wp_public_triage import collection


@unittest.skipUnless("fork" in multiprocessing.get_all_start_methods(), "Linux fork required")
class ParallelCollectionTests(unittest.TestCase):
    def setUp(self):
        self.handles = []
        self.context = multiprocessing.get_context("fork")
        network = patch.object(collection.socket, "create_connection", side_effect=AssertionError("No live sockets"))
        network.start()
        self.addCleanup(network.stop)
        clocks = patch.object(collection, "REQUEST_TIMES", {})
        clocks.start()
        self.addCleanup(clocks.stop)

    def tearDown(self):
        for handle in self.handles:
            handle.close()
            self.assertTrue(handle.closed)
            self.assertNotIn(handle.pid, {child.pid for child in multiprocessing.active_children()})
            if handle.pid is not None:
                with self.assertRaises(ProcessLookupError):
                    os.kill(handle.pid, 0)

    def start(self, url="https://client.example/", **options):
        handle = collection.start_collection(url, **options)
        self.handles.append(handle)
        return handle

    def finish(self, handle):
        result = handle.poll(timeout=max(0, handle.deadline - time.monotonic()))
        self.assertIsNotNone(result)
        self.assertTrue(handle.done)
        self.assertTrue(handle.closed)
        self.assertIs(handle.poll(), result)
        return result

    def test_two_collectors_overlap_and_poll_does_not_wait_for_network(self):
        started_a, started_b, release = [self.context.Event() for _ in range(3)]

        def fetch(fetcher, url):
            (started_a if "first" in url else started_b).set()
            release.wait(2)
            return {"status": 200, "requested_url": url}

        with patch.object(collection.Fetcher, "fetch", fetch):
            first = self.start("https://first.example/", seconds=3)
            second = self.start("https://second.example/", seconds=3)
            self.assertTrue(started_a.wait(1))
            self.assertTrue(started_b.wait(1))
            before = time.monotonic()
            self.assertIsNone(first.poll())
            self.assertIsNone(second.poll())
            self.assertLess(time.monotonic() - before, .15)
            release.set()
            self.assertEqual(self.finish(second)["requested_url"], "https://second.example/")
            self.assertEqual(self.finish(first)["requested_url"], "https://first.example/")

    def test_child_deadline_stops_network_even_when_parent_does_not_poll(self):
        started = self.context.Event()

        def stalled(fetcher, url):
            fetcher.before_request(url)
            started.set()
            time.sleep(5)
            return {"status": 200}

        with patch.object(collection.Fetcher, "fetch", stalled):
            handle = self.start(seconds=.15)
            self.assertTrue(started.wait(1))
            time.sleep(.3)
            self.assertFalse(handle._worker.is_alive(), "The child must enforce its own deadline")
            result = self.finish(handle)
        self.assertTrue(result["deadline_exceeded"])
        self.assertEqual(result["requests"], 1)

    def test_blocking_poll_is_clamped_to_original_deadline(self):
        def stalled(fetcher, url):
            time.sleep(5)

        with patch.object(collection.Fetcher, "fetch", stalled):
            handle = self.start(seconds=.12)
            started = time.monotonic()
            result = handle.poll(timeout=30)
            self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(result["deadline_exceeded"])
        self.assertTrue(handle.closed)

    def test_large_result_is_drained_before_joining_the_child(self):
        body = "x" * collection.MAX_BYTES

        def fetch(fetcher, url):
            return {"requested_url": url, "text": body, "status": 200}

        with patch.object(collection.Fetcher, "fetch", fetch):
            handle = self.start(seconds=2)
            result = self.finish(handle)
        self.assertEqual(result["text"], body)
        self.assertNotIn("error", result)

    def test_cancellation_is_idempotent_and_retains_attempt_count(self):
        started = self.context.Event()

        def stalled(fetcher, url):
            fetcher.before_request(url)
            started.set()
            time.sleep(5)

        with patch.object(collection.Fetcher, "fetch", stalled):
            handle = self.start(seconds=3)
            self.assertTrue(started.wait(1))
            handle.cancel()
            handle.close()
            result = handle.poll()
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["deadline_exceeded"])
        self.assertEqual(result["requests"], 1)

    def test_keyboard_interrupt_reaps_child_before_propagating(self):
        def stalled(fetcher, url):
            time.sleep(5)

        with patch.object(collection.Fetcher, "fetch", stalled):
            handle = self.start(seconds=3)
            with patch.object(handle._receiving, "poll", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    handle.poll(timeout=1)
        self.assertTrue(handle.closed)
        self.assertTrue(handle.poll()["cancelled"])

    def test_out_of_order_results_never_move_a_host_clock_backwards(self):
        def fetch(fetcher, url):
            fetcher.last_request["shared.example"] = 10 if "slow" in url else 20
            if "slow" in url:
                time.sleep(.15)
            return {"status": 200}

        with patch.object(collection.Fetcher, "fetch", fetch):
            slow = self.start("https://slow.example/", seconds=2)
            fast = self.start("https://fast.example/", seconds=2)
            self.finish(fast)
            self.assertEqual(collection.REQUEST_TIMES["shared.example"], 20)
            self.finish(slow)
        self.assertEqual(collection.REQUEST_TIMES["shared.example"], 20)

    def test_hook_errors_are_bounded_and_do_not_expose_the_exception_message(self):
        def reserve(url):
            raise RuntimeError("private fixture detail")

        def fetch(fetcher, url):
            fetcher.before_request(url)
            return {"status": 200}

        with patch.object(collection.Fetcher, "fetch", fetch):
            result = self.finish(self.start(seconds=2, before_request=reserve))
        self.assertIn("RuntimeError", result["error"])
        self.assertNotIn("private fixture detail", str(result))
        self.assertEqual(result["requests"], 0)

    def test_invalid_options_are_rejected_before_spawning(self):
        invalid = [{"seconds": value} for value in (0, -1, float("nan"), float("inf"))]
        invalid += [{"max_requests": 0}, {"binary_body": "yes"}, {"max_bytes": 0},
                    {"robots_cache": []}, {"accept": "text/html\nInjected: yes"}]
        for options in invalid:
            with self.subTest(options=options), patch.object(collection.multiprocessing, "get_context") as context:
                with self.assertRaises(ValueError):
                    collection.start_collection("https://client.example/", **options)
                context.assert_not_called()

    def test_startup_failure_closes_both_pipe_ends_without_leaving_a_child(self):
        pipes = []
        original_pipe = self.context.Pipe
        before = {child.pid for child in multiprocessing.active_children()}

        def pipe(*args, **kwargs):
            endpoints = original_pipe(*args, **kwargs)
            pipes.extend(endpoints)
            return endpoints

        with patch.object(self.context, "Pipe", side_effect=pipe), \
                patch.object(multiprocessing.process.BaseProcess, "start", side_effect=RuntimeError("fixture startup failure")):
            with self.assertRaisesRegex(RuntimeError, "fixture startup failure"):
                collection.start_collection("https://client.example/", seconds=1)
        self.assertEqual(len(pipes), 2)
        self.assertTrue(all(endpoint.closed for endpoint in pipes))
        self.assertEqual({child.pid for child in multiprocessing.active_children()}, before)


if __name__ == "__main__":
    unittest.main()
