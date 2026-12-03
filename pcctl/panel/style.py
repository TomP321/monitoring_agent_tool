"""Panel CSS, identical to the original design."""

CSS = """
.panel-window { background-color: @window_bg_color; background-image: none; }
.panel-strip { padding: 12px 16px; }
.panel-metric { padding: 2px 9px; }
.panel-meter { margin-top: 3px; }
levelbar.panel-meter trough {
    background: alpha(@window_fg_color, .13);
    padding: 0;
    border: 0;
    border-radius: 4px;
    box-shadow: none;
}
levelbar.panel-meter trough block {
    min-width: 0;
    min-height: 4px;
    border: 0;
    border-radius: 4px;
    box-shadow: none;
}
levelbar.panel-meter trough block.empty { background: transparent; }
levelbar.panel-meter trough block.filled { background-color: @accent_color; }
levelbar.panel-meter.warm trough block.filled { background-color: @warning_color; }
.panel-heading { font-weight: 700; }
.panel-chip { min-height: 26px; padding: 2px 10px; border-radius: 20px; }
.panel-chip:checked { background-color: alpha(@accent_color, .17); color: @accent_color; }
.panel-card {
    border: 1px solid alpha(@window_fg_color, .15);
    border-radius: 12px;
    padding: 11px;
    background-color: @card_bg_color;
    color: @card_fg_color;
}
.panel-card:hover { background-color: mix(@card_bg_color, @card_fg_color, .05); }
.panel-card.waiting {
    border-color: alpha(@warning_color, .64);
    background-color: mix(@card_bg_color, @warning_color, .11);
}
.panel-card:checked { box-shadow: inset 0 0 0 2px @accent_color; }
.panel-card.ended { opacity: .63; }
.panel-card-title { font-weight: 700; }
.panel-badge {
    border-radius: 5px;
    padding: 2px 6px;
    font-weight: 700;
    background-color: alpha(@card_fg_color, .08);
}
.panel-badge.working { background-color: alpha(@accent_color, .14); color: @accent_color; }
.panel-badge.waiting { background-color: alpha(@warning_color, .18); color: @warning_color; }
.panel-dot { min-width: 8px; min-height: 8px; border-radius: 100%; }
.panel-dot.claude { background-color: #D97757; }
.panel-dot.codex { background-color: #8E8E93; }
.panel-dot.other { background-color: #4A90D9; }
.panel-who { font-weight: 600; }
.panel-who.claude { color: mix(#D97757, @window_fg_color, .30); }
.panel-who.codex { color: mix(#8E8E93, @window_fg_color, .36); }
.panel-who.other { color: mix(#4A90D9, @window_fg_color, .30); }
.panel-who.manual { color: mix(#78a76c, @window_fg_color, .36); }
.panel-day {
    padding: 5px 9px;
    background-color: mix(@window_bg_color, @window_fg_color, .055);
    font-weight: 600;
}
.panel-event { padding: 4px 9px; }
.panel-compact { font-size: .89em; }
.panel-warning { color: @warning_color; }
.panel-error { color: @error_color; }
.panel-error.dim-label { opacity: .85; }
.panel-screen { background-color: #101010; }
.panel-recording { color: @error_color; font-weight: 700; }
"""
