# Sourced after opt_design, before place_design: the global buffer opt_design put on a search unit's step-loop
# state hand-off enable (the net of 20,000 to 40,000 loads -- 26,358 in the 16 x 16 unit) is kept in clock region
# X4Y5, the centre of the rows the design uses, instead of where the placer puts it before global placement (X4Y2
# in `base` and `explore`, two rows below its driver). A placement constraint: no netlist or cycle changes.
# (On this part every BUFGCE is in column X4.)
foreach b [get_cells -quiet -hierarchical -filter {REF_NAME == BUFGCE && NAME =~ u_srch*}] {
  set n [get_nets -of_objects [get_pins $b/O]]
  set fo [expr {[get_property FLAT_PIN_COUNT $n] - 1}]
  if {$fo > 20000 && $fo < 40000} {
    set_property CLOCK_REGION X4Y5 $b
    puts "WF_PINNED $b $fo X4Y5"
  } else {
    puts "WF_NOT_PINNED $b $fo"
  }
}
