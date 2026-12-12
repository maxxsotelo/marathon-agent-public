import Toybox.Application;
import Toybox.Background;
import Toybox.Lang;
import Toybox.System;
import Toybox.Time;
import Toybox.WatchUi;

// M0 connection spike. The app class is loaded by the background process
// too, so it carries (:background); getInitialView and onBackgroundData
// only ever run in the foreground.
(:background)
class SpikeApp extends Application.AppBase {

    function initialize() {
        AppBase.initialize();
    }

    function getInitialView() {
        Background.registerForTemporalEvent(new Time.Duration(5 * 60));
        return [new SpikeView()];
    }

    function getServiceDelegate() {
        return [new SpikeService()];
    }

    function onBackgroundData(data) {
        Application.Storage.setValue("spike", data);
        WatchUi.requestUpdate();
    }
}
