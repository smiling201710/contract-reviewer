"""Import PySide6-Fluent-Widgets một chỗ, chặn dòng quảng cáo thư viện in ra khi import."""

import contextlib
import io

with contextlib.redirect_stdout(io.StringIO()):
    import qfluentwidgets  # noqa: F401
    from qfluentwidgets import (  # noqa: F401
        BodyLabel,
        CaptionLabel,
        CardWidget,
        CheckBox,
        ComboBox,
        DoubleSpinBox,
        FluentIcon,
        FluentWindow,
        InfoBar,
        InfoBarPosition,
        LineEdit,
        ListWidget,
        MessageBox,
        MessageBoxBase,
        NavigationItemPosition,
        PasswordLineEdit,
        PlainTextEdit,
        PrimaryPushButton,
        ProgressBar,
        PushButton,
        SegmentedWidget,
        SmoothScrollArea,
        SpinBox,
        StrongBodyLabel,
        SubtitleLabel,
        TableWidget,
        Theme,
        TitleLabel,
        TransparentPushButton,
        setTheme,
    )
