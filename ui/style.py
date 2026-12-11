"""Look and feel: light, flat, blue accent, in the spirit of Microsoft's Fluent design."""

ACCENT = "#0078d4"

STYLESHEET = f"""
QWidget {{ font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", sans-serif; font-size: 10pt; color: #201f1e; }}
QMainWindow, #content {{ background: #ffffff; }}
#header {{ background: {ACCENT}; }}
#header QLabel {{ color: #ffffff; font-size: 12pt; font-weight: 600; }}
#nav {{ background: #f3f2f1; border: none; border-right: 1px solid #e1dfdd; outline: none; padding-top: 8px; }}
#nav::item {{ padding: 9px 16px; border-left: 3px solid transparent; }}
#nav::item:hover {{ background: #edebe9; }}
#nav::item:selected {{ background: #ffffff; color: #201f1e; border-left: 3px solid {ACCENT}; font-weight: 600; }}
#steps {{ background: #ffffff; border: none; border-right: 1px solid #e1dfdd; outline: none; }}
#steps::item {{ padding: 6px 10px; color: #605e5c; }}
#steps::item:selected {{ background: #ffffff; color: {ACCENT}; font-weight: 600; }}
#pageTitle {{ font-size: 16pt; font-weight: 600; color: {ACCENT}; }}
#pageSubtitle {{ color: #605e5c; }}
QGroupBox {{ border: 1px solid #e1dfdd; border-radius: 4px; margin-top: 14px; padding: 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; font-weight: 600; }}
QPushButton {{ background: #ffffff; border: 1px solid #8a8886; border-radius: 2px; padding: 5px 16px; min-width: 70px; }}
QPushButton:hover {{ background: #f3f2f1; }}
QPushButton[primary="true"] {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff; }}
QPushButton[primary="true"]:hover {{ background: #106ebe; }}
QPushButton:disabled {{ background: #f3f2f1; border-color: #c8c6c4; color: #a19f9d; }}
.error {{ color: #a4262c; }}
.warning {{ color: #8a5100; }}
.ok {{ color: #107c10; }}
.muted {{ color: #605e5c; }}
"""
