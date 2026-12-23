"""The checks that wait on the host: an engine run, the RMIDI check, the common audio output, a sing request waiting for
its page, and the tests' own Node scripts. Each ``check_*`` coroutine of these modules is awaited by the Node test
``test/waits.test.mjs`` in one Pyodide interpreter of that Node process, where Node's event loop runs every wait as it
does in the product (``harness``). pytest does not collect them."""
