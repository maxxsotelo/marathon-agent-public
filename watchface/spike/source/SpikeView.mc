import Toybox.Application;
import Toybox.Graphics;
import Toybox.Lang;
import Toybox.System;
import Toybox.Time;
import Toybox.WatchUi;

// Foreground only (no (:background) annotation): draws the time and the
// last result the background service stored.
class SpikeView extends WatchUi.WatchFace {

    function initialize() {
        WatchFace.initialize();
    }

    function onUpdate(dc) {
        var w = dc.getWidth();
        var h = dc.getHeight();
        var cx = w / 2;
        var justify = Graphics.TEXT_JUSTIFY_CENTER | Graphics.TEXT_JUSTIFY_VCENTER;

        dc.setColor(Graphics.COLOR_BLACK, Graphics.COLOR_BLACK);
        dc.clear();
        dc.setColor(Graphics.COLOR_WHITE, Graphics.COLOR_TRANSPARENT);

        // Time, 12-hour, no AM/PM.
        var clock = System.getClockTime();
        var hour = clock.hour % 12;
        if (hour == 0) {
            hour = 12;
        }
        var timeText = hour.toString() + ":" + clock.min.format("%02d");
        dc.drawText(cx, h * 25 / 100, Graphics.FONT_NUMBER_MEDIUM, timeText, justify);

        // Status lines.
        var lines = statusLines();
        var font = Graphics.FONT_SMALL;
        var lineH = dc.getFontHeight(font);
        var y = h * 50 / 100;
        for (var i = 0; i < lines.size(); i++) {
            dc.drawText(cx, y + i * lineH, font, lines[i], justify);
        }
    }

    function statusLines() {
        var value = Application.Storage.getValue("spike");
        if (value == null || !(value instanceof Dictionary)) {
            return ["WAITING..."];
        }
        var stored = value as Dictionary;
        if (stored["err"] != null) {
            return ["SET URL+KEY IN SETTINGS"];
        }

        var feedText = "FEED: " + orDash(stored["feed"]);
        if (stored["feedRoute"] != null) {
            feedText = feedText + " " + stored["feedRoute"].toString();
        }

        var agoText = "AGO: -";
        var at = stored["at"];
        if (at != null) {
            var ago = (Time.now().value() - at) / 60;
            agoText = "AGO: " + ago.toString() + " min";
        }

        return [feedText, "PLAIN: " + orDash(stored["plain"]), agoText];
    }

    function orDash(value) {
        if (value == null) {
            return "-";
        }
        return value.toString();
    }
}
