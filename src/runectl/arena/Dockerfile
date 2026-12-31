# The sandbox every attempt runs in. "runectl arena setup" downloads or builds it.
FROM kalilinux/kali-rolling:latest

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
        # base
        bash coreutils file xxd binutils curl wget git jq unzip unrar p7zip-full \
        netcat-traditional socat ca-certificates bc sqlite3 \
        # for pip: some libraries below have no wheel for the Python in Kali and are compiled
        cmake pkg-config python3-dev \
        libgmp-dev libmpfr-dev libmpc-dev libssl-dev libffi-dev \
        # pwn / rev (rizin: modern radare2 fork; ltrace/strace: catch the easy
        # strcmp/syscall wins before reaching for angr; upx-ucl: unpack packed
        # binaries — binary is `upx`; rz-ghidra: the decompiler, `pdg` inside rizin;
        # libc6-i386: 32-bit challenge binaries do not start without it; qemu-user:
        # ARM/MIPS binaries; gcc-aarch64: build and run ARM source; patchelf: run a binary
        # against the libc it shipped with)
        gdb gdbserver radare2 rizin rz-ghidra ltrace strace upx-ucl checksec binwalk foremost \
        libc6-i386 qemu-user patchelf nasm ropper \
        gcc-aarch64-linux-gnu libc6-dev-arm64-cross \
        python3 python3-pip python3-venv \
        # crypto / misc (pari-gp: `gp`, factorint and lattice reduction; gmp-ecm:
        # `ecm`, medium factors of a large modulus)
        openssl hashid pari-gp gmp-ecm \
        # web (php/node: run and test the challenge's own source; dirb: small
        # path wordlists in /usr/share/dirb/wordlists)
        sqlmap gobuster ffuf wfuzz whatweb dirb php-cli nodejs \
        # forensics / stego (sleuthkit: disk-image mmls/fls/icat/tsk_recover;
        # poppler-utils: pdftotext/pdfdetach/pdfinfo; sox/ffmpeg: audio +
        # spectrograms; multimon-ng: DTMF/POCSAG decode)
        exiftool steghide stegseek fcrackzip sleuthkit poppler-utils pngcheck qpdf \
        sox ffmpeg multimon-ng \
        # misc: QR/barcode decoding (zbarimg) and text in images (tesseract)
        zbar-tools tesseract-ocr tesseract-ocr-eng \
        # osint (dnsutils: dig, nslookup)
        whois dnsutils \
        # network (capinfos ships in wireshark-common; nmap: live targets;
        # aircrack-ng: WEP/WPA capture cracking)
        tshark wireshark-common scapy nmap aircrack-ng \
        # cracking (wordlists: rockyou)
        john hashcat wordlists \
        # zsteg deps
        ruby ruby-dev build-essential \
    && gunzip -f /usr/share/wordlists/rockyou.txt.gz \
    && rm -rf /var/lib/apt/lists/*

# zsteg: PNG/BMP LSB stego. one_gadget: single-gadget RCE addresses for pwn ROP.
RUN gem install zsteg one_gadget --no-document

RUN python3 -m pip install --break-system-packages --no-cache-dir \
        pwntools \
        ROPgadget \
        pycryptodome \
        gmpy2 \
        angr \
        z3-solver \
        volatility3 \
        requests \
        beautifulsoup4 \
        pyjwt \
        flask-unsign \
        sympy \
        pillow \
        numpy

# setup.sh runs "uv sync", so it has to run inside the checkout. A failure here must fail the
# build: without pwndbg, run_gdb prints less than the playbooks count on.
RUN git clone --depth 1 --branch 2026.10.28 https://github.com/pwndbg/pwndbg /opt/pwndbg \
    && cd /opt/pwndbg && ./setup.sh

# run_gdb runs as ctf, and pwndbg only writes a gdbinit for root.
RUN useradd -m -s /bin/bash ctf \
    && mkdir -p /ctf \
    && echo "source /opt/pwndbg/gdbinit.py" > /home/ctf/.gdbinit \
    && chown -R ctf:ctf /ctf /opt/pwndbg /home/ctf/.gdbinit

USER ctf
WORKDIR /ctf

CMD ["sleep", "infinity"]
