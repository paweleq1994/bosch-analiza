"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const db = JSON.parse(fs.readFileSync(path.join(root, "docs/assets/data.json"), "utf8"));
const source = fs.readFileSync(path.join(root, "docs/assets/app.js"), "utf8");
const scope = vm.createContext({});
vm.runInContext(source.slice(0, source.indexOf("function route(){")), scope);
scope.database = db;
vm.runInContext("DB=database", scope);

const withoutReview = vm.runInContext('verifiedVideoMinuteLink("7285","7814","21")', scope);
assert.ok(withoutReview.includes("21′"));
assert.ok(!withoutReview.includes("youtube.com/watch"));

const cue = {
    match_id: "7814",
    player_id: "7285",
    minute: "21",
    url: "https://www.youtube.com/watch?v=hcfb9Ttmswo&t=100s",
};
scope.verifiedCue = cue;
vm.runInContext("DB.analysis.verified_goal_video_cues=[verifiedCue]", scope);
const withReview = vm.runInContext('verifiedVideoMinuteLink("7285","7814","21")', scope);
assert.ok(withReview.includes("t=100s"));
assert.ok(withReview.includes("YouTube"));
assert.ok(!withReview.includes("<details"));
scope.reviewedScorer={player_id:"7285",name:"Tomasz Sołowiej",goals:2,minutes:["21","30"]};
const mixedMinutes=vm.runInContext('goalMinutes(reviewedScorer,"7814")',scope);
assert.equal((mixedMinutes.match(/youtube.com\/watch/g)||[]).length,1);
assert.ok(mixedMinutes.includes("30′"));
assert.ok(!vm.runInContext('goalMinutes(reviewedScorer,"other-match")',scope).includes("youtube.com/watch"));
scope.reviewedMatch={id:"7814",goal_protocol:{scorers:[scope.reviewedScorer],source_url:"https://podlaskaliga.pl/wydarzenie/test/"}};
const matchGoals=vm.runInContext('goalMatchTable(reviewedMatch)',scope);
assert.ok(matchGoals.includes("t=100s"));
assert.ok(matchGoals.includes("Minuta meczu / nagranie"));
assert.match(matchGoals,/czas filmu może różnić się od minuty meczu/i);
assert.ok(vm.runInContext('goalMinutes({...reviewedScorer,minute_uncertain:true},"7814")',scope).includes("nieczytelna"));
vm.runInContext('verifiedCue.verification_source="broadcast_commentary_captions"',scope);
assert.ok(vm.runInContext('verifiedVideoMinuteLink("7285","7814","21")',scope).includes("YouTube — komentarz"));
vm.runInContext('verifiedCue.verification_source="matched_recording_audio"',scope);
assert.ok(vm.runInContext('verifiedVideoMinuteLink("7285","7814","21")',scope).includes("dopasowany po dźwięku"));
const audioList=vm.runInContext('verifiedGoalVideos(DB.matches.filter(match=>match.id==="7814"))',scope);
assert.ok(audioList.includes("Obejrzane akcje: 0"));
assert.ok(audioList.includes("Dopasowane po dźwięku: 1"));
assert.ok(vm.runInContext('dataQuality()', scope).includes("video-goal-review-queue.md"));
scope.rejectedVideo={status:"rejected",review_reason:"Boisko odkryte zamiast hali <test>"};
const rejectedLabel=vm.runInContext("videoReviewLabel(rejectedVideo)",scope);
assert.ok(rejectedLabel.includes("Powiązanie odrzucone"));
assert.ok(rejectedLabel.includes("&lt;test&gt;"));
assert.ok(!rejectedLabel.includes("<test>"));

scope.database=JSON.parse(fs.readFileSync(path.join(root,"docs/assets/data.json"),"utf8"));
vm.runInContext("DB=database",scope);
const zubryGoals=vm.runInContext('goalMatchTable(DB.matches.find(match=>match.id==="orlik26-2"))',scope);
assert.equal((zubryGoals.match(/youtube.com\/watch/g)||[]).length,9);
const zubryClips=vm.runInContext('verifiedGoalVideos(DB.matches.filter(match=>match.id==="orlik26-2"))',scope);
assert.ok(zubryClips.includes("Obejrzane akcje: 9"));
assert.ok(zubryClips.includes("1:53"));
assert.ok(!zubryClips.includes("4wmjAbdBHl4"));
assert.equal(vm.runInContext('verifiedGoalVideos([])',scope),"");
const allClips=vm.runInContext('verifiedGoalVideos(DB.matches)',scope);
assert.ok(allClips.includes("Komentarz gola — napisy automatyczne"));
assert.ok(allClips.includes("Obejrzana akcja"));

const reviewedOrlik2025 = ["11793", "11798", "12011", "12014", "12026", "12029", "12041"];
for(const id of [...reviewedOrlik2025, "13920", "13935", "13969", "13972"]){
    const fixture=scope.database.matches.find(match=>match.id===id);
    const cues=scope.database.analysis.verified_goal_video_cues.filter(cue=>cue.match_id===id);
    assert.equal(cues.filter(cue=>cue.side==="bosch").length,fixture.gf);
    assert.equal(cues.filter(cue=>cue.side==="opponent").length,fixture.ga);
    scope.fixture=fixture;
    const matchTable=vm.runInContext("goalMatchTable(fixture)",scope);
    const videos=vm.runInContext("verifiedGoalVideos([fixture])",scope);
    const urls=cues.map(cue=>cue.url.replaceAll("&","&amp;"));
    assert.equal(new Set(urls).size,fixture.gf+fixture.ga);
    for(const url of urls){
        assert.ok(matchTable.includes('href="'+url+'"'));
        assert.ok(videos.includes('href="'+url+'"'));
    }
    if(fixture.ga)assert.ok(matchTable.includes("Bramki stracone · "+fixture.opponent));
}

const orlik=scope.database.matches.filter(fixture=>fixture.sid==="orlik-2026");
assert.equal(orlik.length,15);
for(const fixture of orlik){
    scope.fixture=fixture;
    const matchTable=vm.runInContext("goalMatchTable(fixture)",scope);
    const cues=scope.database.analysis.verified_goal_video_cues.filter(c=>c.match_id===fixture.id);
    assert.equal(cues.filter(c=>c.side==="opponent").length,fixture.ga);
    assert.equal(cues.filter(c=>c.side==="bosch").length,fixture.gf);
    for(const cue of cues){
        assert.match(cue.channel,/^Marta /);
        assert.ok(matchTable.includes('href="'+cue.url.replaceAll("&","&amp;")+'"'));
    }
    if(fixture.id==="orlik26-4")assert.ok(matchTable.includes("Autorstwo ostatniego dotknięcia pozostaje sporne."));
}

const dudkoFirst=vm.runInContext('verifiedVideoMinuteLink("10860","13969","13","opponent")',scope);
assert.ok(dudkoFirst.indexOf("lW2UREEXQW0&amp;t=745s")>=0);
assert.ok(dudkoFirst.indexOf("kVvQ0W43l9s&amp;t=1022s")>dudkoFirst.indexOf("lW2UREEXQW0"));
assert.match(dudkoFirst, /<a class="recording-primary"[^>]+lW2UREEXQW0[^>]*>.*Główne nagranie<\/a>/);
assert.match(dudkoFirst, /<span class="recording-channel">Marta [^<]+<\/span>/);
assert.match(dudkoFirst, /<details class="recording-backups"><summary>Zapasowe nagranie<\/summary><a[^>]+kVvQ0W43l9s/);
const dudkoSecond=vm.runInContext('verifiedVideoMinuteLink("10860","13969","21","opponent")',scope);
assert.ok(dudkoSecond.includes("XJz8j25SShs&amp;t=330s"));
assert.ok(dudkoSecond.indexOf("kVvQ0W43l9s&amp;t=1652s")>dudkoSecond.indexOf("XJz8j25SShs"));
const dudkoMinutes=vm.runInContext('goalMinutes({player_id:"10860",minutes:["13","21"]},"13969","opponent")',scope);
assert.ok(dudkoMinutes.includes('class="goal-minutes"'));
assert.equal((dudkoMinutes.match(/class="recording-primary"/g)||[]).length,2);
assert.equal((dudkoMinutes.match(/<details class="recording-backups">/g)||[]).length,2);
const fixtureVideos=scope.database.matches.find(match=>match.id==="13969").videos;
const martaFirstIndex=fixtureVideos.findIndex(clip=>clip.video_id==="lW2UREEXQW0");
const plpIndex=fixtureVideos.findIndex(clip=>clip.video_id==="kVvQ0W43l9s");
assert.ok(martaFirstIndex>=0 && plpIndex>martaFirstIndex);

scope.bajaga = scope.database.matches.find(match => match.id === "8452");
const historicalTable = vm.runInContext("goalMatchTable(bajaga)", scope);
assert.match(historicalTable, /Moniuszko Adrian<\/a><\/td><td>1<\/td><td>Minuta niepodana w PLP/);

const cupVideo = scope.database.videos.find(video => video.id === "Sglay1fT-00");
scope.cupVideo = cupVideo;
const cupLinks = vm.runInContext("videoReviewLabel(cupVideo)", scope);
for (const goal of cupVideo.cup_goals) {
    assert.ok(cupLinks.includes("watch?v=" + cupVideo.id + "&amp;t=" + goal.timestamp_seconds + "s"));
    assert.ok(cupLinks.includes(goal.scorer));
}

const duplicateLinks=vm.runInContext(`
    DB.analysis.verified_goal_video_cues=[
        {side:"opponent",player_id:"8",match_id:"future",minute:"20",url:"https://www.youtube.com/watch?v=Marta000002&t=77s",
         fallbacks:[{channel:"Podlaska Liga Piłkarska",url:"https://www.youtube.com/watch?v=PLP00000001&t=998s"}]},
        {side:"opponent",player_id:"8",match_id:"future",minute:"20",occurrence:2,url:"https://www.youtube.com/watch?v=Marta000002&t=91s"}
    ];
    goalMinutes({player_id:"8",minutes:["20","20"]},"future","opponent")
`,scope);
assert.equal((duplicateLinks.match(/t=77s/g)||[]).length,1);
assert.ok(duplicateLinks.indexOf("t=998s")>duplicateLinks.indexOf("t=77s"));
assert.ok(duplicateLinks.indexOf("t=91s")>duplicateLinks.indexOf("t=998s"));

console.log("Verified reviewed goal links in profiles, match tables, records and filtered footage list; unreviewed minutes stay unlinked.");
