{
  x86Checks.monitoring-baseline =
    { pythonCheck, ... }: pythonCheck "monitoring-baseline" { scripts.monitoring-baseline = [ ]; };
}
