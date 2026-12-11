# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""The real send() against real local SMTP servers over TLS (aiosmtpd, a throwaway CA made with openssl). The point: mail and the SMTP password must
never travel on a connection whose certificate was not verified for the host name, and never in clear text unless SMTP_TLS=none is chosen.

Skipped unless aiosmtpd and openssl are available (they are test tools only; the portal itself needs neither)."""
import shutil
import socket
import ssl
import subprocess
import sys
import textwrap
import time

import pytest

from app import mailer
from app.config import Settings
from app.mailer import MailError

aiosmtpd = pytest.importorskip("aiosmtpd")
pytestmark = pytest.mark.skipif(shutil.which("openssl") is None, reason="openssl not installed")

SERVER = textwrap.dedent('''
    import signal, ssl, sys
    from aiosmtpd.controller import Controller
    class H:
        async def handle_DATA(self, server, session, envelope, **kw):
            open(sys.argv[5], "a").write("SUBJECT=" + [l for l in envelope.content.decode().splitlines() if l.startswith("Subject:")][0][9:] + " TLS=" + str(session.ssl is not None) + "\\n")
            return "250 OK"
    mode, port, cert, key = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    if mode == "plain":
        c = Controller(H(), hostname="127.0.0.1", port=port)
    else:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER); ctx.load_cert_chain(cert, key)
        c = Controller(H(), hostname="127.0.0.1", port=port, **({"ssl_context": ctx} if mode == "ssl" else {"tls_context": ctx, "require_starttls": True}))
    c.start(); print("ready", flush=True); signal.pause()
''')


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run(*args):
    subprocess.run(args, check=True, capture_output=True)


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{d}/ca.key", "-out", f"{d}/ca.pem", "-days", "2", "-subj", "/CN=Test CA",
        "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")      # Python 3.13 requires the key usage

    def leaf(name, dns):
        run("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", f"{d}/{name}.key", "-out", f"{d}/{name}.csr", "-subj", f"/CN={dns}", "-addext", f"subjectAltName=DNS:{dns}")
        (d / f"{name}.ext").write_text(f"subjectAltName=DNS:{dns}\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nbasicConstraints=CA:FALSE\n")
        run("openssl", "x509", "-req", "-in", f"{d}/{name}.csr", "-CA", f"{d}/ca.pem", "-CAkey", f"{d}/ca.key", "-CAcreateserial", "-out", f"{d}/{name}.pem", "-days", "2", "-extfile", f"{d}/{name}.ext")
    leaf("good", "localhost")
    leaf("wrongname", "other.example")
    (d / "server.py").write_text(SERVER)
    return d


@pytest.fixture
def servers(pki, tmp_path):
    procs, inbox = [], tmp_path / "inbox.txt"
    inbox.write_text("")

    def start(mode, cert="good"):
        port = free_port()
        p = subprocess.Popen([sys.executable, str(pki / "server.py"), mode, str(port), f"{pki}/{cert}.pem", f"{pki}/{cert}.key", str(inbox)], stdout=subprocess.PIPE, text=True)
        procs.append(p)
        assert p.stdout.readline().strip() == "ready"
        return port
    start.inbox = lambda: inbox.read_text().splitlines()
    yield start
    for p in procs:
        p.terminate()
        p.wait(timeout=5)


def message(tag):
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "noreply@x.test", "jo@acme.com", tag
    m.set_content("hello")
    return m


def trust(pki):
    return ssl.create_default_context(cafile=f"{pki}/ca.pem")


def settings(port, tls, host="localhost", **kw):
    return Settings(smtp_host=host, smtp_port=port, smtp_tls=tls, **kw)


def test_starttls_with_a_certificate_valid_for_the_host_name_is_delivered_over_tls(pki, servers):
    port = servers("starttls")
    mailer.send(settings(port, "starttls"), message("ok-starttls"), tls_context=trust(pki))
    assert servers.inbox() == ["SUBJECT=ok-starttls TLS=True"]


def test_implicit_ssl_with_a_valid_certificate_is_delivered(pki, servers):
    port = servers("ssl")
    mailer.send(settings(port, "ssl"), message("ok-ssl"), tls_context=trust(pki))
    assert len(servers.inbox()) == 1 and servers.inbox()[0].startswith("SUBJECT=ok-ssl")


@pytest.mark.parametrize("how,expect", [
    ("wrong host name in the certificate", "Hostname mismatch"),
    ("a certificate authority that is not trusted", "local issuer"),
    ("the host given as an IP address", "IP address mismatch"),
])
def test_an_unverified_certificate_is_refused_and_nothing_is_delivered(pki, servers, how, expect):
    if how.startswith("wrong"):
        port, ctx, host = servers("starttls", cert="wrongname"), trust(pki), "localhost"
    elif how.startswith("a certificate"):
        port, ctx, host = servers("starttls"), ssl.create_default_context(), "localhost"
    else:
        port, ctx, host = servers("starttls"), trust(pki), "127.0.0.1"
    with pytest.raises(MailError, match=expect):
        mailer.send(settings(port, "starttls", host=host, smtp_user="u", smtp_pass="pw"), message("must-not-arrive"), tls_context=ctx)
    assert servers.inbox() == []


def test_implicit_ssl_with_an_untrusted_certificate_is_refused(pki, servers):
    port = servers("ssl")
    with pytest.raises(MailError, match="local issuer"):
        mailer.send(settings(port, "ssl"), message("must-not-arrive"), tls_context=ssl.create_default_context())
    assert servers.inbox() == []


def test_a_server_with_no_tls_is_refused_in_both_secure_modes(pki, servers):
    port = servers("plain")
    with pytest.raises(MailError, match="STARTTLS"):
        mailer.send(settings(port, "starttls"), message("must-not-arrive"), tls_context=trust(pki))
    with pytest.raises(MailError):
        mailer.send(settings(port, "ssl"), message("must-not-arrive"), tls_context=trust(pki))
    assert servers.inbox() == []


def test_clear_text_happens_only_when_explicitly_chosen(pki, servers):
    port = servers("plain")
    mailer.send(settings(port, "none"), message("explicit-none"))
    assert servers.inbox() == ["SUBJECT=explicit-none TLS=False"]


def test_the_password_is_never_sent_on_an_unverified_connection(pki, servers):
    """The credential is only offered after TLS is verified: a refused handshake must fail before any login attempt."""
    port = servers("starttls", cert="wrongname")
    with pytest.raises(MailError) as e:
        mailer.send(settings(port, "starttls", smtp_user="user", smtp_pass="S3CR3T-PASSWORD"), message("x"), tls_context=trust(pki))
    assert "S3CR3T-PASSWORD" not in str(e.value) and servers.inbox() == []
