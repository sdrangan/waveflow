# Over-constrain placement and physical optimization: 0.3 ns more setup uncertainty on ap_clk (removed before routing
# by relax_route.tcl). A tool setting: the clock stays 4 ns.
set_clock_uncertainty -setup 0.3 [get_clocks ap_clk]
