-- Runs inside BizHawk (emulator.py starts it). It presses the buttons that it is given and writes down what the game does. It never writes into the game.
-- JOB is the folder of the job, with job.lua (the settings) and words.txt (the buttons of every frame). It leaves its files there, and status.txt when it is done.
local job = dofile(JOB..'/job.lua')
local function put(name, text) local f = assert(io.open(JOB..'/'..name, 'wb')) f:write(text) f:close() end
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}

local ok, err = pcall(function()
  client.unpause() client.enablerewind(false) memory.usememorydomain('WRAM')
  local b, w, s = memory.readbyte, memory.read_u16_le, memory.read_s16_le
  local function fast() client.speedmode(3200) emu.limitframerate(false) end
  local function press(v) local pad = {} for k = 1, 12 do pad['P1 '..keys[k]] = math.floor(v / 2^(16-k)) % 2 == 1 end joypad.set(pad) end
  local function step(v) press(v) emu.frameadvance() end
  local function dump(name, domain, size, from) put(name, memory.read_bytes_as_binary_string(from or 0, size, domain)) end
  local function row(n) return string.format('%d,%d,%d,%d,%d,%d,%d,%d,%d,%d\n', n, w(0x1018), w(0x1016), w(0x101c), w(0x101a), b(0x10c1), b(0x10c0), s(0x10ea), w(0x10a2), w(0x10a6)) end
  local function begin(state)               -- the emulator says nothing when it cannot load a state, so look whether this is the right race
    for try = 1, 5 do savestate.load(state, true) if b(0x124) == job.map and b(0x1012) == job.driver and b(0x148) > 0 then return end emu.frameadvance() end
    error('the state of the countdown could not be loaded: '..state)
  end
  local function alive(n) put('alive.txt', n) end        -- the program outside sees by this that frames go by
  alive(0)
  local words = {} for line in io.lines(JOB..'/words.txt') do words[#words+1] = tonumber(line) end
  fast()

  if job.kind == 'start' then           -- the way through the menus is played; then: when is GO, a state of the countdown, and the console's memory at GO
    for i = 1, #words do step(words[i]) if i % 60 == 0 then alive(i) end end
    local before, go = memorysavestate.savecorestate(), nil
    for i = 1, 900 do step(0) if b(0x100) > 0 and b(0x148) > 0 then go = i break end end
    assert(go and go >= job.countdown, 'the race did not start')
    memorysavestate.loadcorestate(before)
    for i = 1, go - job.countdown do step(0) end
    savestate.save(JOB..'/countdown.State', true)
    for i = 1, job.countdown do step(0) end
    dump('vram.bin', 'VRAM', 65536) dump('cgram.bin', 'WRAM', 512, 0x3a80)          -- this core does not show its colour memory; the game keeps its colours here
    put('start.txt', go..' '..b(0x124)..' '..b(0x1012))

  elseif job.kind == 'play' then        -- plays all buttons. job.go: so many of them come before GO
    if job.state then begin(job.state) end
    if job.watch then client.speedmode(100) emu.limitframerate(true) end
    local rows, next_, shots = {}, 1, job.shots or {}
    if job.go == 0 then dump('go.ram', 'WRAM', 131072) end
    for i = 1, #words do
      step(words[i])
      if i % 60 == 0 then alive(i) end
      if i == job.go then dump('go.ram', 'WRAM', 131072) end
      if i > job.go then
        rows[#rows+1] = row(i - job.go)
        if shots[next_] == i - job.go then client.screenshot(JOB..'/shot-'..shots[next_]..'.png') next_ = next_ + 1 end
      end
      if job.watch and job.fast_until and i == job.fast_until then client.speedmode(100) emu.limitframerate(true) end
    end
    put('trace.csv', table.concat(rows))
    if job.after then for i = 1, job.after do step(0) end client.screenshot(JOB..'/result.png') end
    if job.watch then put('status.txt', 'done') while true do emu.frameadvance() end end

  elseif job.kind == 'race' then        -- for the judge: every button, and all of the console's work RAM and cartridge RAM in every frame from GO to the finish. It judges nothing itself
    local facts, out, last, sums, n = {}, assert(io.open(JOB..'/memory.bin', 'wb')), {}, {}, 0
    local function fact(name, value) facts[#facts+1] = name..'\t'..tostring(value)..'\n' end
    local function sizes(when)
      local list = memory.getmemorydomainlist()
      for i = 0, 40 do local d = list[i] if d then local size = memory.getmemorydomainsize(d) fact(when..'.'..d, size..' '..memory.hash_region(0, size, d)) end end
    end
    local blocks = {} for i = 0, 31 do blocks[#blocks+1] = {'WRAM', i * 4096, 4096, i * 16} end blocks[33] = {'CARTRAM', 0, 2048, 512}
    local function record()             -- number of changed pages, then page number and 256 bytes for each of them
      local got = {}
      for k, q in ipairs(blocks) do
        local sum = memory.hash_region(q[2], q[3], q[1])
        if sum ~= sums[k] then
          sums[k] = sum
          local s = memory.read_bytes_as_binary_string(q[2], q[3], q[1])
          for i = 0, q[3] / 256 - 1 do
            local page, at = s:sub(i * 256 + 1, i * 256 + 256), q[4] + i
            if page ~= last[at] then last[at] = page got[#got+1] = string.pack('<I2', at)..page end
          end
        end
      end
      out:write(string.pack('<I2', #got), table.concat(got))
    end
    fact('version', client.getversion()) fact('system', emu.getsystemid()) fact('romhash', gameinfo.getromhash())
    for k, v in pairs(gameinfo.getoptions()) do fact('option.'..k, v) end
    fact('movie', movie.isloaded())
    local ok, core = pcall(function() return client.getconfig().RecentCores:Peek() end) fact('core', ok and core or 'not said')      -- the settings of this job name no core, so this is the one that was loaded
    if job.state then begin(job.state) end
    local function go() record() sizes('go') end
    if job.go == 0 then go() end
    for i = 1, #words do
      step(words[i])
      if i % 60 == 0 then alive(i) end
      if i == job.go then go() end
      if i > job.go then
        record() n = i - job.go
        if b(0x10c1) >= job.finish then break end
      end
    end
    out:close()
    fact('frames', n) sizes('end') fact('frame', emu.framecount())
    for i = 1, job.after do step(0) if i % 60 == 0 then alive(-i) end end
    sizes('after') dump('after.ram', 'WRAM', 131072) dump('after.cart', 'CARTRAM', 2048) if job.picture then client.screenshot(JOB..'/result.png') end
    put('facts.txt', table.concat(facts))

  elseif job.kind == 'drive' then       -- somebody drives; every button is written down
    begin(job.state)
    if not job.test then                  -- the race stands still until the driver is ready. These keys mean nothing to the game, so they are not part of the race
      client.speedmode(100) emu.limitframerate(true) client.pause()
      local told = -9
      while true do
        local held = input.get()
        if held['Space'] or held['X1 Start'] or held['J1 B10'] then break end
        if os.clock() - told > 3 then told = os.clock() gui.addmessage('Press the space bar to start the countdown') put('waiting.txt', told) end
        emu.yield()
      end
      client.unpause()
    end
    local f = assert(io.open(JOB..'/driven.csv', 'w'))
    local n, over = 0, 0
    while over < 180 and not (job.test and n == #words) do
      if job.test then press(words[n+1]) end
      emu.frameadvance() n = n + 1
      local pad, v = joypad.get(1), 0
      for k = 1, 12 do if pad[keys[k]] then v = v + 2^(16-k) end end
      f:write(string.format('%d,%d,%d\n', n, v, b(0x10c1)))
      if n % 60 == 0 then f:flush() alive(n) end
      if b(0x10c1) >= 128 + job.laps then over = over + 1 end
    end
    f:close()
  end
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
