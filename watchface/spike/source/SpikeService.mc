import Toybox.Application;
import Toybox.Background;
import Toybox.Communications;
import Toybox.Lang;
import Toybox.System;
import Toybox.Time;

// Runs in the background process every 5 minutes: GET /feed, then GET
// /plain, both asking for JSON, and hand the two response codes back.
(:background)
class SpikeService extends System.ServiceDelegate {

    var _base = "";
    var _key = "";
    var _feedCode = null;
    var _feedRoute = null;

    function initialize() {
        ServiceDelegate.initialize();
    }

    function onTemporalEvent() {
        _base = readSetting("relayUrl");
        _key = readSetting("faceKey");

        // Strip trailing "/" so base + "/feed" never doubles the slash.
        while (_base.length() > 0 && "/".equals(_base.substring(_base.length() - 1, _base.length()))) {
            _base = _base.substring(0, _base.length() - 1);
        }

        if (_base.length() == 0 || _key.length() == 0) {
            Background.exit({"err" => "settings"});
            return;
        }

        fetch("/feed", method(:onFeed));
    }

    function onFeed(responseCode as Number, data as Dictionary or String or Null) as Void {
        _feedCode = responseCode;
        if (data instanceof Dictionary) {
            _feedRoute = (data as Dictionary)["route"];
        }
        fetch("/plain", method(:onPlain));
    }

    function onPlain(responseCode as Number, data as Dictionary or String or Null) as Void {
        Background.exit({
            "feed" => _feedCode,
            "feedRoute" => _feedRoute,
            "plain" => responseCode,
            "at" => Time.now().value()
        });
    }

    function fetch(path, callback) {
        Communications.makeWebRequest(
            _base + path,
            null,
            {
                :method => Communications.HTTP_REQUEST_METHOD_GET,
                :headers => {"X-Face-Key" => _key},
                :responseType => Communications.HTTP_RESPONSE_CONTENT_TYPE_JSON
            },
            callback
        );
    }

    function readSetting(name) {
        var value = Application.Properties.getValue(name);
        if (value == null) {
            return "";
        }
        return value.toString();
    }
}
