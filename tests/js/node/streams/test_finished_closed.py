"""``finished`` on a stream that is over already calls back without a fault."""

from __future__ import annotations

import io

import pytest

from fastenough.js.node.runtime import Runtime


@pytest.mark.slow
def test_finished_on_a_closed_stream() -> None:
    out, err = io.StringIO(), io.StringIO()
    runtime = Runtime(stdout=out, stderr=err, env={})
    runtime.run_script(
        """
        const { PassThrough, finished } = require('stream');
        const closed = new PassThrough();
        closed.on('close', () => {
          finished(closed, (error) => console.log('closed', error.code));
        });
        closed.destroy();
        const failed = new PassThrough();
        failed.on('error', () => {
          finished(failed, (error) => console.log('failed', error.message));
        });
        failed.destroy(new Error('boom'));
        """,
        url="[eval]",
    )
    assert runtime.run_loop() == 0
    assert (out.getvalue(), err.getvalue()) == (
        "closed ERR_STREAM_PREMATURE_CLOSE\nfailed boom\n",
        "",
    )
