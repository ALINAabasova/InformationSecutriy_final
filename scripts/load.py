"""Load every CPU core of this computer. For the demo with the host collector."""
import multiprocessing
import sys
import time


def burn(stop_at: float) -> None:
    while time.time() < stop_at:
        sum(i * i for i in range(10_000))


if __name__ == "__main__":
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    cores = multiprocessing.cpu_count()
    print(f"Loading {cores} cores for {seconds} seconds")
    workers = [
        multiprocessing.Process(target=burn, args=(time.time() + seconds,)) for _ in range(cores)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
