"""Build the NCO gate ``sincos_lut_s4`` (``tests/gates/nco/gates.py``): codegen, then csynth.

    python -m tests.gates.nco.sincos_lut_s4_build                  # through csynth (what xsi_prereqs runs)
    python -m tests.gates.nco.sincos_lut_s4_build --through compare  # the whole system flow
"""
if __name__ == "__main__":
    from tests.gates.nco.gates import cli  # run_dag_cli: the DAG and its command line

    cli("sincos_lut_s4")
