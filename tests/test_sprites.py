"""The exec stream format, as observed on a real Sprite on 28 Nov 2026:
b'\x01Python 3.13.17\n\x01pip 26.3 ...\n\x03\x00'."""
import httpx

from plusone.gateway import Gateway
from plusone.schema import FrontdeskResult, Job
from plusone.sprites import demux, run_frontdesk


def test_demux_matches_the_real_exec_stream():
    raw = b"\x01Python 3.13.17\n\x01x86_64\n\x02warn: something\n\x03\x00"
    assert demux(raw) == ("Python 3.13.17\nx86_64\n", "warn: something\n", 0)
    assert demux(b"\x01oops\n\x03\x01")[2] == 1
    assert demux(b"plain body") == ("plain body", "", None)


def test_run_frontdesk_rejoins_a_result_line_split_across_chunks():
    res = FrontdeskResult(thread_id="19bf77729bcb3a44", guest_email="dana@example.com", intent="new_request",
                          intent_confidence=0.9, fishing=0.1, duration_min=30, guest_tz="Europe/Berlin",
                          language="de", replied=True)
    line = ("PLUSONE_RESULT " + res.model_dump_json()).encode()
    body = (b"\x01PLUSONE_CALLS []\n\x01" + line[:40] + b"\x01" + line[40:] + b"\n"
            + b"\x02Traceback: PLUSONE_RESULT {not from stdout}\n\x03\x00")

    def handler(request):
        assert request.url.path == "/v1/gateway/custom/c1/v1/sprites/plusone-frontdesk/exec"
        return httpx.Response(200, content=body)

    gw = Gateway(role="desk", transport=httpx.MockTransport(handler))
    job = Job(thread_id="19bf77729bcb3a44", guest_email="dana@example.com")
    got, calls = run_frontdesk(gw, "https://api.sprites.dev/v1/gateway/custom/c1", job)
    assert got == res and calls == []
