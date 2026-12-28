"""E2, fila llena (clase C, venta sin abrir): cuentas nuevas a 200/s; desde la 3 001, 503 queue_full."""
from locust import constant_throughput, task

from common import Account, Base


class Late(Base):
    wait_time = constant_throughput(2)

    @task
    def arrive(self):
        Account(self.client).join()
