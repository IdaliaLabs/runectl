import secrets
import socketserver

M = 2**61 - 1

with open("flag.txt") as f:
    FLAG = f.read().strip()


class Lottery:
    def __init__(self):
        self.a = secrets.randbelow(M - 2) + 2
        self.c = secrets.randbelow(M)
        self.state = secrets.randbelow(M)

    def draw(self):
        self.state = (self.a * self.state + self.c) % M
        return self.state


class Handler(socketserver.StreamRequestHandler):
    timeout = 120

    def say(self, line):
        self.wfile.write((line + "\n").encode())

    def handle(self):
        lottery = Lottery()
        self.say("Last six draws:")
        for _ in range(6):
            self.say(str(lottery.draw()))
        self.say("Call the next three, one per line.")
        for _ in range(3):
            try:
                guess = self.rfile.readline(64).decode("ascii", "replace").strip()
            except TimeoutError:
                return
            if guess != str(lottery.draw()):
                self.say("No.")
                return
        self.say(f"Jackpot. {FLAG}")


socketserver.ThreadingTCPServer.allow_reuse_address = True
socketserver.ThreadingTCPServer(("0.0.0.0", 9002), Handler).serve_forever()
