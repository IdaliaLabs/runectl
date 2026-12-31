import random
import socketserver

ROUNDS = 60
SECONDS_PER_ANSWER = 5

with open("flag.txt") as f:
    FLAG = f.read().strip()


class Handler(socketserver.StreamRequestHandler):
    timeout = SECONDS_PER_ANSWER

    def say(self, line):
        self.wfile.write((line + "\n").encode())

    def handle(self):
        self.say(f"Quickfire. {ROUNDS} questions, {SECONDS_PER_ANSWER} seconds each. Whole numbers only.")
        for number in range(1, ROUNDS + 1):
            a, b = random.randint(100, 999), random.randint(100, 999)
            c = random.randint(2, 50)
            kind = random.choice(["plus", "times", "remainder"])
            if kind == "plus":
                question, answer = f"{a} plus {b} times {c}", a + b * c
            elif kind == "times":
                question, answer = f"the sum of {a} and {b}, times {c}", (a + b) * c
            else:
                question, answer = f"the remainder when {a * b} is divided by {c}", a * b % c
            self.say(f"[{number}/{ROUNDS}] What is {question}?")
            try:
                reply = self.rfile.readline(64).decode("ascii", "replace").strip()
            except TimeoutError:
                self.say("Too slow.")
                return
            if reply != str(answer):
                self.say("Wrong.")
                return
        self.say(f"Well done. {FLAG}")


socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer(("0.0.0.0", 9001), Handler).serve_forever()
