import pytest

from shorts_studio.channel_analytics import NotConnectedError, fetch_channel_analytics, fetch_video_analytics
from shorts_studio.config import Settings


class FakeRequest:
    def __init__(self, payload):
        self._payload = payload

    def execute(self):
        return self._payload


class FakeReports:
    fail_country = False

    def query(self, **kwargs):
        dimensions = kwargs.get("dimensions") or ""
        metrics = kwargs.get("metrics") or ""
        filters = kwargs.get("filters") or ""
        if dimensions == "country" and self.fail_country:
            raise RuntimeError("backend exploded")
        if dimensions == "elapsedVideoTimeRatio":
            rows = [["0.5", 0.9, 0.6], ["0.01", 2.1, 0.82], ["1", 0.4, 0.3]]
        elif dimensions == "day":
            if "averageViewDuration" in metrics:
                rows = [["2026-12-08", 1000, 15000, 20.0, 5, 1], ["2026-12-09", 2500, 40000, 22.0, 9, 0]]
            else:
                rows = [["2026-12-08", 1000, 15000], ["2026-12-09", 2500, 40000]]
        elif dimensions == "video":
            if "averageViewPercentage" in metrics:
                rows = [["vid1", 5000, 20000, 32.5, 110.0, 300, 20, 5, 12],
                        ["vid2", 3000, 9000, 21.0, 65.0, 100, 4, 1, 3]]
            else:
                rows = [["vid1", 5000, 20000, 32.5], ["vid2", 3000, 9000, 21.0]]
        elif dimensions == "insightTrafficSourceType":
            rows = [["SHORTS", 68316, 9525], ["YT_SEARCH", 1955, 278]]
        elif dimensions == "insightPlaybackLocationType":
            rows = [["SHORTS_FEED", 70692, 9924], ["WATCH", 45, 2]]
        elif dimensions == "subscribedStatus":
            rows = [["UNSUBSCRIBED", 70699, 9921], ["SUBSCRIBED", 40, 6]]
        elif dimensions == "deviceType":
            rows = [["MOBILE", 43699, 5789], ["DESKTOP", 1000, 300]]
        elif dimensions == "creatorContentType":
            rows = [["shorts", 70739, 9927]]
        elif dimensions == "country":
            rows = [["US", 19979, 3000], ["PH", 21543, 2900]]
        elif dimensions == "ageGroup,gender":
            rows = [["age18-24", "female", 20.0], ["age18-24", "male", 30.0], ["age25-34", "female", 10.0]]
        elif metrics == "averageViewPercentage":
            rows = [[148.8]]
        elif filters:
            rows = [[5000, 20000, 32.5, 300, 20, 5, 12, 1, 110.0]]
        else:
            rows = [[70739, 900000, 28.4, 1200, 150, 20, 300, 50]]
        return FakeRequest({"rows": rows})


class FakeAnalytics:
    def reports(self):
        return FakeReports()


class FakeChannels:
    def list(self, mine=None, part=None):
        return FakeRequest({"items": [{
            "id": "UCtest",
            "snippet": {"title": "Pink-Flyod", "customUrl": "@PinkFlyod",
                        "thumbnails": {"medium": {"url": "https://img/avatar.jpg"}}},
            "statistics": {"subscriberCount": "12345", "viewCount": "999999", "hiddenSubscriberCount": False},
        }]})


class FakeVideos:
    def list(self, part=None, id=None):
        return FakeRequest({"items": [
            {"id": "vid1", "snippet": {"title": "First hit", "publishedAt": "2026-11-01T00:00:00Z",
                                       "thumbnails": {"medium": {"url": "https://img/v1.jpg"}}},
             "contentDetails": {"duration": "PT59S"},
             "statistics": {"viewCount": "5000", "likeCount": "300", "commentCount": "20"}},
            {"id": "vid2", "snippet": {"title": "Second hit", "publishedAt": "2026-11-02T00:00:00Z",
                                       "thumbnails": {"medium": {"url": "https://img/v2.jpg"}}},
             "contentDetails": {"duration": "PT1M5S"},
             "statistics": {"viewCount": "3000", "likeCount": "100", "commentCount": "4"}},
        ]})


class FakeYouTube:
    def channels(self):
        return FakeChannels()

    def videos(self):
        return FakeVideos()


def fake_build(name, version, credentials=None):
    return FakeAnalytics() if name == "youtubeAnalytics" else FakeYouTube()


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data")


def test_fetch_shapes_totals_daily_and_top_videos(settings):
    payload = fetch_channel_analytics(settings, days=28, build_factory=fake_build,
                                      credentials=object(), cache={})
    assert payload["channel"]["title"] == "Pink-Flyod"
    assert payload["channel"]["subscribers"] == 12345
    assert payload["totals"]["views"] == 70739
    assert payload["totals"]["minutes_watched"] == 900000
    assert payload["totals"]["average_view_duration_s"] == 28.4
    assert payload["totals"]["average_view_percentage"] == 148.8
    assert payload["totals"]["subscribers_net"] == 250
    assert payload["period"]["days"] == 28
    assert payload["daily"][1] == {"date": "2026-12-09", "views": 2500, "minutes_watched": 40000,
                                   "average_view_duration_s": 22.0, "subscribers_gained": 9, "subscribers_lost": 0}
    assert payload["top_videos"][0]["title"] == "First hit"
    assert payload["top_videos"][0]["views"] == 5000
    assert payload["top_videos"][0]["likes"] == 300
    assert payload["top_videos"][0]["average_view_percentage"] == 110.0
    assert payload["top_videos"][1]["thumbnail_url"] == "https://img/v2.jpg"


def test_fetch_includes_audience_breakdowns(settings):
    payload = fetch_channel_analytics(settings, days=28, build_factory=fake_build,
                                      credentials=object(), cache={})
    assert payload["traffic_sources"][0] == {"source": "SHORTS", "views": 68316, "minutes_watched": 9525}
    assert payload["playback_locations"][0]["location"] == "SHORTS_FEED"
    assert payload["subscribed_status"][1]["status"] == "SUBSCRIBED"
    assert payload["devices"][0]["device"] == "MOBILE"
    assert payload["content_types"] == [{"type": "SHORTS", "views": 70739, "minutes_watched": 9927}]
    assert [entry["country"] for entry in payload["geographies"]] == ["PH", "US"]
    assert payload["demographics"][0] == {"age_group": "18-24", "gender": "female", "viewer_percentage": 20.0}


def test_optional_breakdown_failure_degrades_to_empty(settings):
    class FlakyReports(FakeReports):
        def query(self, **kwargs):
            if kwargs.get("dimensions") == "country":
                raise RuntimeError("backend exploded")
            return super().query(**kwargs)

    class FlakyAnalytics:
        def reports(self):
            return FlakyReports()

    def build(name, version, credentials=None):
        return FlakyAnalytics() if name == "youtubeAnalytics" else FakeYouTube()

    payload = fetch_channel_analytics(settings, days=28, build_factory=build, credentials=object(), cache={})
    assert payload["geographies"] == []
    assert payload["totals"]["views"] == 70739


def test_fetch_video_includes_sorted_retention(settings):
    payload = fetch_video_analytics(settings, "abcdefghijk", days=28, build_factory=fake_build,
                                    credentials=object(), cache={})
    assert payload["video"]["title"] == "First hit"
    assert payload["video"]["duration_s"] == 59
    assert payload["totals"]["views"] == 5000
    assert payload["totals"]["average_view_percentage"] == 110.0
    assert [point["elapsed_ratio"] for point in payload["retention"]] == [0.01, 0.5, 1.0]
    assert payload["retention"][0]["audience_watch_ratio"] == 2.1
    assert payload["traffic_sources"][0]["source"] == "SHORTS"


def test_fetch_video_rejects_bad_id(settings):
    with pytest.raises(ValueError, match="video"):
        fetch_video_analytics(settings, "nope", days=28, build_factory=fake_build,
                              credentials=object(), cache={})


def test_not_connected_without_saved_token(settings):
    settings.data_dir.mkdir(parents=True)
    with pytest.raises(NotConnectedError, match="youtube_auth"):
        fetch_channel_analytics(settings, days=28, build_factory=fake_build, cache={})


def test_invalid_days_rejected(settings):
    with pytest.raises(ValueError, match="days"):
        fetch_channel_analytics(settings, days=14, build_factory=fake_build, credentials=object(), cache={})


def test_second_call_uses_cache(settings):
    calls = []

    def counting_build(name, version, credentials=None):
        calls.append(name)
        return fake_build(name, version, credentials)

    cache = {}
    fetch_channel_analytics(settings, days=7, build_factory=counting_build, credentials=object(), cache=cache)
    first = len(calls)
    fetch_channel_analytics(settings, days=7, build_factory=counting_build, credentials=object(), cache=cache)
    assert len(calls) == first
