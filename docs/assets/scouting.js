"use strict";
let data;
const $=id=>document.getElementById(id);
const esc=v=>String(v??"—").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const val=(v,d=2)=>Number.isFinite(Number(v))&&v!==null?Number(v).toLocaleString("pl-PL",{maximumFractionDigits:d}):"—";
const ratio=(r,k)=>r&&r.matches?val(r[k]/r.matches):"—";
const info=(label,v)=>'<div class="metric"><small>'+esc(label)+'</small><b>'+esc(v)+'</b></div>';
const stats=r=>r?info("Liga",r.tier===1?"I liga":r.tier===2?"II liga":"—")+info("Miejsce",r.position!=null?r.position+".":"—")+info("Mecze",r.matches)+info("Punkty",r.points)+info("Bilans",r.wins+"-"+r.draws+"-"+r.losses)+info("Bramki",r.gf+":"+r.ga)+info("PPG",ratio(r,"points"))+info("Gole/mecz",ratio(r,"gf"))+info("Stracone/mecz",ratio(r,"ga")):'<div class="note">Brak porównywalnego wyniku z tej edycji.</div>';
function pick(t){return t.current_hall||t.orlik||t.hall}
function availableSeasons(t){return [t.hall?"Hala 2025/26":null,t.orlik?"Orlik 2026":null,t.current_hall?"Hala 2026/27":null].filter(Boolean)}
function resultsLabel(t){const count=availableSeasons(t).length;return count>1?"Wyniki z "+count+" sezonów":count===1?"Wyniki z 1 sezonu":"Brak wyników sezonowych"}
function keyPlayers(t,limit=8){
    const players=t.players.slice(0,limit);
    if(!players.length)return '<p class="note">Dane zawodników tej drużyny oczekują na aktualizację z PLP.</p>';
    const sources=new Map(players.filter(p=>p.source_url?.includes('/lista/')).map(p=>[p.source_url,p.source_season]));
    return '<h3>Kluczowi zawodnicy — liderzy goli i asyst</h3><div class="table-card"><table class="table"><thead><tr><th>Zawodnik</th><th>Sezon</th><th>Mecze</th><th>Gole</th><th>Asysty</th><th>G+A</th></tr></thead><tbody>'+
        players.map(p=>'<tr><td>'+((p.profile_url||p.source_url)?'<a href="'+esc(p.profile_url||p.source_url)+'" target="_blank" rel="noopener noreferrer">'+esc(p.name)+' ↗</a>':esc(p.name))+'</td><td>'+esc(p.source_season||"Archiwum")+'</td><td>'+val(p.apps,0)+'</td><td>'+val(p.goals,0)+'</td><td>'+val(p.assists,0)+'</td><td>'+val(p.goals+p.assists,0)+'</td></tr>').join('')+
        '</tbody></table></div><p class="mini">Liderzy według goli i asyst z podanych sezonów. Aktualny skład trzeba potwierdzić przed meczem.</p>'+
        (sources.size?'<p class="small">Źródła: '+[...sources].map(([url,season])=>'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">Statystyki PLP · '+esc(season)+' ↗</a>').join(' · ')+'</p>':'');
}
function allTimeThreats(t){
    const scorers=t.all_time_players?.scorers||[];
    const keepers=t.all_time_players?.goalkeepers||[];
    if(!scorers.length&&!keepers.length)return '';
    const name=p=>'<a href="'+esc(p.profile_url)+'" target="_blank" rel="noopener noreferrer">'+esc(p.name)+' ↗</a>';
    const club=p=>' <span class="small">W zespole: '+esc(p.club_season)+'.</span>';
    const sources=new Map();
    for(const p of [...scorers,...keepers]){
        sources.set(p.source_url,p.rating!=null?'Bramkarze all time':'Gole i asysty all time');
        sources.set(p.club_source_url,(p.rating!=null?'Bramkarze · ':'Skład · ')+p.club_season);
    }
    return '<h3>Zagrożenia — cała kariera PLP (all time)</h3>'+
        '<p class="small">Dorobek z całej kariery w PLP, także z innych klubów. Wskazuje doświadczenie zawodników; skład na najbliższy mecz trzeba potwierdzić.</p>'+
        (scorers.length?'<h4>Skuteczni strzelcy</h4><ul>'+scorers.map(p=>'<li><strong>'+name(p)+'</strong> — '+val(p.goals,0)+' goli, '+val(p.assists,0)+' asyst w '+val(p.apps,0)+' meczach PLP.'+club(p)+'</li>').join('')+'</ul>':'')+
        (keepers.length?'<h4>Bramkarze z klasyfikacji all time</h4><ul>'+keepers.map(p=>'<li><strong>'+name(p)+'</strong> — '+val(p.apps,0)+' meczów PLP, średnia ocen bramkarza: '+val(p.rating)+'.'+club(p)+'</li>').join('')+'</ul>':'')+
        '<p class="mini">Źródła: '+[...sources].map(([url,label])=>'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>').join(' · ')+'</p>';
}
function teamCard(t){const badge=t.status==="confirmed_from_table"?"Potwierdzony uczestnik":t.origin==="promoted_II"?"Awans z II ligi (założenie)":"";const source=t.current_hall?"Hala 2026/27":t.orlik?"Orlik 2026":"Hala 2025/26";return '<div class="card scouting-card" tabindex="0" role="button" data-id="'+esc(t.id)+'">'+(badge?'<span class="pill">'+badge+'</span>':'')+'<h3>'+esc(t.name)+'</h3><div class="row"><span class="muted">Siła przed sezonem</span><span class="score">'+val(t.strength,1)+'</span></div><div class="scorebar"><div style="width:'+Math.max(0,Math.min(t.strength||0,100))+'%"></div></div><p>'+source+': '+(pick(t)?.position!=null?pick(t).position+'. miejsce · ':'')+(pick(t)?.tier===1?'I liga · ':pick(t)?.tier===2?'II liga · ':'')+(pick(t)?.points??"—")+' pkt · '+(pick(t)?.gf??"—")+':'+(pick(t)?.ga??"—")+'</p><div class="row"><span class="small">'+esc(resultsLabel(t))+'</span><span class="small">Raport →</span></div></div>'}
function htmlRows(t){let result='';for(const [name,r] of [...(t.current_hall?[["Hala 2026/27",t.current_hall]]:[]),["Hala 2025/26",t.hall],["Orlik 2026",t.orlik]])result+='<h3>'+name+'</h3><div class="metric-grid">'+stats(r)+'</div>';return result}
function list(items){return '<ul>'+items.map(s=>'<li>'+esc(s)+'</li>').join("")+'</ul>'}
function matchArchive(t){
    const history=t.h2h;
    const matches=history.matches.slice().sort((a,b)=>b.date.localeCompare(a.date));
    const heading='<h3>Archiwum meczów Bosch — '+esc(t.name)+'</h3>';
    if(!matches.length)return heading+'<p class="note">Brak bezpośrednich meczów w archiwum Boscha.</p>';
    const summary='<div class="metric-grid">'+info("Mecze",history.games)+info("Wygrane Boscha",history.wins)+
        info("Remisy",history.draws)+info("Porażki Boscha",history.losses)+info("Bramki Bosch : rywal",history.gf+":"+history.ga)+'</div>';
    const rows=matches.map(m=>{
        const result=m.gf>m.ga?"Wygrana":m.gf<m.ga?"Porażka":"Remis";
        const style=m.gf>m.ga?"win":m.gf<m.ga?"loss":"draw";
        const details='index.html#/match/'+encodeURIComponent(m.id);
        const videos=m.video_count?' · '+m.video_count+' wideo':"";
        return '<tr><td>'+esc(m.date)+'</td><td>'+esc(m.season)+'</td><td>'+esc(m.opponent)+'</td><td><strong class="'+style+'">'+
            esc(m.gf+":"+m.ga)+'</strong><br><span class="small">'+result+'</span></td><td><a href="'+details+'">Szczegóły'+
            esc(videos)+'</a></td><td>'+(m.event_link?'<a href="'+esc(m.event_link)+'" target="_blank" rel="noopener noreferrer">Protokół PLP ↗</a>':"—")+'</td></tr>';
    }).join("");
    return heading+summary+'<p class="small">Wyniki z perspektywy Boscha, od najnowszego spotkania. Archiwum ligowe obejmuje wszystkie dostępne sezony, także wcześniejsze nazwy rywala.</p>'+
        '<div class="table-card"><table class="table h2h-table"><thead><tr><th>Data</th><th>Sezon</th><th>Rywal w protokole</th><th>Wynik Boscha</th><th>Mecz i wideo</th><th>Źródło</th></tr></thead><tbody>'+rows+'</tbody></table></div>';
}
function detailed(id){const t=data.teams.find(x=>x.id===id);if(!t)return;$("detail").innerHTML='<div class="detail-box" id="team-report"><div class="row"><h2>'+esc(t.name)+'</h2><button class="btn noprint" id="close-detail">Zamknij</button></div><p class="small">Status uczestnictwa: '+(t.status==="confirmed_from_table"?"POTWIERDZONE W TABELI":"PROGNOZA")+' · Siła: '+val(t.strength,1)+'/100 · Dostępne wyniki: '+esc(availableSeasons(t).join(' i '))+'</p><div class="note">'+esc(t.warning)+'</div><h3>Statystyki źródłowe</h3>'+htmlRows(t)+keyPlayers(t)+allTimeThreats(t)+matchArchive(t)+'<h3>Na co zwrócić uwagę (wnioski z liczb)</h3>'+list(t.statistical_watchouts)+'<h3>Plan A — wstępne hipotezy</h3>'+list(t.plan_a)+'<h3>Plan B</h3>'+list(t.plan_b)+'<h3>Oficjalne protokoły rywala</h3>'+(t.season_match_details?.length?'<div class="table-card"><table class="table"><thead><tr><th>Data</th><th>Mecz</th><th>Wynik</th><th>Źródło</th></tr></thead><tbody>'+t.season_match_details.map(m=>'<tr><td>'+esc(m.date)+'</td><td>'+esc(m.title)+'</td><td>'+esc(m.gf+":"+m.ga)+'</td><td>'+(m.url?'<a target="_blank" rel="noopener noreferrer" href="'+esc(m.url)+'">PLP ↗</a>':'PLP')+'</td></tr>').join("")+'</tbody></table></div>':'<p class="note">Nie zweryfikowano jeszcze kompletnych protokołów tej drużyny.</p>')+'<h3>Archiwalne nagrania z meczów Boscha</h3>'+(t.videos?.length?'<ul>'+t.videos.map(v=>'<li><a href="'+esc(v.url)+'" target="_blank" rel="noopener noreferrer">'+esc(v.title||"Nagranie")+' ↗</a> · '+esc(v.date)+'</li>').join("")+'</ul>':'<p class="note">Brak przypisanych nagrań bezpośrednich spotkań.</p>')+'<p class="note">Filmy są źródłami archiwalnymi, nie zweryfikowaną analizą taktyczną. Bez obejrzenia nie oceniamy pressingu ani schematów gry.</p></div>';$("close-detail").onclick=()=>{$("detail").innerHTML=""};$("detail").scrollIntoView({behavior:"smooth",block:"start"});}
function renderList(){const q=$("filter").value.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"");let ts=data.teams.filter(t=>t.name.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g,"").includes(q));const sort=$("order").value;ts.sort((a,b)=>sort==="name"?a.name.localeCompare(b.name,"pl"):sort==="attack"?(pick(b)?.gf/pick(b)?.matches||0)-(pick(a)?.gf/pick(a)?.matches||0):sort==="defense"?(pick(a)?.ga/pick(a)?.matches||0)-(pick(b)?.ga/pick(b)?.matches||0):(b.strength||0)-(a.strength||0));$("team-grid").innerHTML=ts.map(teamCard).join("");$("team-grid").querySelectorAll(".scouting-card").forEach(el=>{el.onclick=()=>detailed(el.dataset.id);el.onkeydown=event=>{if(event.key==="Enter")detailed(el.dataset.id)}})}

function comparisonTeams(){
    const ownTeam=data.bosch;
    return [{id:"bosch",name:ownTeam.name,current_hall:ownTeam.current_hall,hall:ownTeam.hala_2025_26,orlik:ownTeam.orlik_2026,strength:ownTeam.strength},...data.teams];
}
function populateSelectors(){
    const opponentOptions=data.teams.map(team=>'<option value="'+esc(team.id)+'">'+esc(team.name)+'</option>').join("");
    const boschOption='<option value="bosch">'+esc(data.bosch.name)+' (nasz zespół)</option>';
    for(const identifier of ["cmp1","cmp2"]){
        $(identifier).innerHTML=boschOption+opponentOptions;
    }
    $("card-team").innerHTML=opponentOptions;
    $("cmp1").value="bosch";
    $("cmp2").value=data.teams[0]?.id||"bosch";
}
function leagueLabel(season){
    return season?.tier===1?"I liga":season?.tier===2?"II liga":"—";
}
function compare(){
    const selectableTeams=comparisonTeams();
    const firstTeam=selectableTeams.find(team=>team.id===$("cmp1").value);
    const secondTeam=selectableTeams.find(team=>team.id===$("cmp2").value);

    if(!firstTeam||!secondTeam){
        $("comparison").innerHTML='<p class="note">Wybierz dwa zespoły do porównania.</p>';
        return;
    }

    if(firstTeam.id===secondTeam.id){
        $("comparison").innerHTML='<p class="note">Wybierz dwa różne zespoły.</p>';
        return;
    }

    const rows=[
        ["Siła (0–100)",val(firstTeam.strength,1),val(secondTeam.strength,1)],
        ...(firstTeam.current_hall || secondTeam.current_hall ? [
            ["Hala 2026/27 · mecze",val(firstTeam.current_hall?.matches,0),val(secondTeam.current_hall?.matches,0)],
            ["Hala 2026/27 · punkty",val(firstTeam.current_hall?.points,0),val(secondTeam.current_hall?.points,0)],
            ["Hala 2026/27 · gole/mecz",ratio(firstTeam.current_hall,"gf"),ratio(secondTeam.current_hall,"gf")]
        ] : []),
        ["Hala 2025/26: liga",leagueLabel(firstTeam.hall),leagueLabel(secondTeam.hall)],
        ["Hala 2025/26: mecze",val(firstTeam.hall?.matches,0),val(secondTeam.hall?.matches,0)],
        ["Hala 2025/26: PPG",ratio(firstTeam.hall,"points"),ratio(secondTeam.hall,"points")],
        ["Hala 2025/26: gole/mecz",ratio(firstTeam.hall,"gf"),ratio(secondTeam.hall,"gf")],
        ["Hala 2025/26: stracone/mecz",ratio(firstTeam.hall,"ga"),ratio(secondTeam.hall,"ga")],
        ["Orlik: liga",leagueLabel(firstTeam.orlik),leagueLabel(secondTeam.orlik)],
        ["Orlik: mecze",val(firstTeam.orlik?.matches,0),val(secondTeam.orlik?.matches,0)],
        ["Orlik: PPG",ratio(firstTeam.orlik,"points"),ratio(secondTeam.orlik,"points")],
        ["Orlik: gole/mecz",ratio(firstTeam.orlik,"gf"),ratio(secondTeam.orlik,"gf")],
        ["Orlik: stracone/mecz",ratio(firstTeam.orlik,"ga"),ratio(secondTeam.orlik,"ga")],
        ["Dostępne wyniki",availableSeasons(firstTeam).join(" i "),availableSeasons(secondTeam).join(" i ")]
    ];
    const disclaimer=firstTeam.id==="bosch"||secondTeam.id==="bosch"
        ?'<p class="small">Porównywane sezony mogą pochodzić z różnych klas rozgrywkowych. Poziom ligi uwzględnia model siły; same średnie bramek i punktów nie korygują tej różnicy.</p>'
        :"";
    $("comparison").innerHTML='<div class="table-card"><table class="table"><thead><tr><th>Miara</th><th>'+esc(firstTeam.name)+'</th><th>'+esc(secondTeam.name)+'</th></tr></thead><tbody>'+rows.map(row=>'<tr>'+row.map(cell=>'<td>'+esc(cell)+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>'+disclaimer;
}
function matchCard(){const t=data.teams.find(x=>x.id===$("card-team").value);if(!t)return;$("pre-match").innerHTML='<div class="detail-box"><span class="eyebrow">Bosch Service Tech-Car vs '+esc(t.name)+'</span><h2>Plan na mecz · wydruk</h2><p>Siła: '+val(t.strength,1)+'/100; wyniki: '+esc(availableSeasons(t).join(' i '))+' · '+(t.status==="confirmed_from_table"?"Udział potwierdzony przez PLP":"Udział prognozowany")+'</p><div class="note">Obserwacje wideo: brak. Wszystkie warianty taktyczne wymagają sprawdzenia w boju; nie są potwierdzonym opisem stylu rywala.</div><h3>Trzy główne wskazówki</h3>'+list(t.statistical_watchouts.slice(0,3))+'<h3>Plan A</h3>'+list(t.plan_a)+'<h3>Plan B</h3>'+list(t.plan_b)+keyPlayers(t,3)+allTimeThreats(t)+matchArchive(t)+'<h3>Przed pierwszym gwizdkiem</h3><p>Potwierdzić skład obu drużyn, sygnały pressingu, zadania bramkarza i przepisy gry. Po meczu zestawić plan z rzeczywistymi obserwacjami.</p></div>'}
function bosch(){const h=data.bosch.hala_2025_26,o=data.bosch.orlik_2026;$("bosch-data").innerHTML=(data.bosch.current_hall?'<h3>Hala 2026/27</h3><div class="metric-grid">'+stats(data.bosch.current_hall)+'</div>':'')+'<p class="lead">Mocną stroną Orlika 2026 była defensywa: 17 straconych bramek w 15 spotkaniach. Wynik na hali wymaga osobnej analizy ustawienia i gry.</p><h3>Orlik 2026</h3><div class="metric-grid">'+stats(o)+'</div><h3>Hala 2025/26</h3><div class="metric-grid">'+info("Mecze",h.matches)+info("Punkty",h.points)+info("Bramki",h.gf+":"+h.ga)+info("Gole/mecz",val(h.gf/h.matches))+info("Stracone/mecz",val(h.ga/h.matches))+'</div><div class="note">Przed meczem ustalcie pozycje i zadania zawodników oraz potwierdźcie, kto może zagrać. Statystyki występów, goli i asyst nie określają ustawienia zespołu.</div>'}
function sources(){const m=data.meta;$("method").innerHTML='<div class="detail-box"><h3>Status uczestników</h3><p>'+(m.forecast_not_confirmed?'Lista uczestników jest prognozą do czasu publikacji tabeli PLP.':'Drużyny i ich wyniki pochodzą z oficjalnej tabeli I ligi halowej 2026/27.')+'</p><h3>Model siły 0–100</h3><p>Wyniki i PPG, różnica bramek, gole/mecz i stracone/mecz. Model v2: 65% Orlik 2026, 35% Hala 2025/26. Różne punkty odniesienia dla I i II ligi: awans z II ligi nie oznacza przewagi nad czołówką I ligi. Mała próba ma mniejszy wpływ, a brakujące sezony nie są traktowane jako porażki. Skala jest relatywną metryką scoutingową, a nie prawdopodobieństwem wygranej.</p><h3>Zakres danych i wideo</h3><p>Przy każdej drużynie podajemy sezony, dla których PLP opublikowała wyniki. Ocena siły przed sezonem opiera się na Orliku 2026 i hali 2025/26.</p><p>Brak zweryfikowanych współczesnych nagrań skutkuje statusem „tylko statystyki”. Nie formułujemy stwierdzeń o schematach taktycznych bez obejrzenia materiału i podania znacznika czasu. Dane zawodników mogą pochodzić ze starszych sezonów.</p><h3>Dorobek all time</h3><p>Zagrożenia uwzględniają do trzech strzelców z największą liczbą goli w karierze oraz do dwóch bramkarzy z największą liczbą występów. Powiązanie z klubem pochodzi z najnowszych dostępnych tabel sezonowych; transfer do innego zespołu w nowszej edycji wyklucza dawne przypisanie. Liczby all time obejmują całą karierę PLP i nie są dodawane do statystyk sezonu ani oceny siły drużyny.</p><h3>Aktualizacja</h3><p>Wyniki Boscha są aktualizowane osobnym procesem. Wyniki rywali i tabele indywidualne PLP są odświeżane automatycznie. Przy zawodnikach podajemy sezon oraz źródło statystyk.</p><h3>Oficjalne źródła</h3><div class="source-links">'+(m.source_links||[]).map(s=>'<a href="'+esc(s.url)+'" target="_blank" rel="noopener noreferrer">'+esc(s.label)+' ↗</a>').join("")+'</div><p class="small">Snapshot: '+esc(m.snapshot)+'</p></div>'}
(async()=>{document.documentElement.dataset.theme=localStorage.getItem("bosch-theme")||"dark";$("theme").onclick=()=>{const x=document.documentElement.dataset.theme==="dark"?"light":"dark";document.documentElement.dataset.theme=x;localStorage.setItem("bosch-theme",x)};try{const response=await fetch("assets/scouting.json",{cache:"no-cache"});if(!response.ok)throw Error("HTTP "+response.status);data=await response.json();$("meta").textContent=data.teams.length+(data.meta.forecast_not_confirmed?" kandydatów do gry":" rywali w oficjalnej tabeli I ligi")+" · "+data.meta.snapshot;populateSelectors();$("filter").oninput=renderList;$("order").onchange=renderList;renderList();bosch();compare();matchCard();sources();["cmp1","cmp2"].forEach(id=>$(id).onchange=compare);$("card-team").onchange=matchCard;document.querySelectorAll(".tabs button").forEach(b=>b.onclick=()=>{document.querySelectorAll(".tabs button,.tab").forEach(el=>el.classList.remove("active"));b.classList.add("active");$(b.dataset.tab).classList.add("active")});if(location.hash.startsWith("#team="))detailed(decodeURIComponent(location.hash.slice(6)));}catch(err){$("team-grid").textContent="Błąd odczytu scoutingu: "+err.message}})();
