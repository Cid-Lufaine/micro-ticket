"""E2, full queue (class C, sale not open): new accounts at 200/s; from number 3,001, 503 queue_full."""
from locust import constant_throughput, task

from common import Account, Base


class Late(Base):
    wait_time = constant_throughput(2)

    @task
    def arrive(self):
        Account(self.client).join()
