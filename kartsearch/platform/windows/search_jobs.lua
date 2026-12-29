-- Runs inside BizHawk (search_jobs.py starts it), for the search only. The judge does not use this file, so a change here voids no verdict. It never writes into the game.
local job = dofile(JOB..'/job.lua')
local function put(name, text) local f = assert(io.open(JOB..'/'..name, 'wb')) f:write(text) f:close() end
local keys = {'B','Y','Select','Start','Up','Down','Left','Right','A','X','L','R'}

local ok, err = pcall(function()
  client.unpause() client.enablerewind(false) memory.usememorydomain('WRAM')
  client.speedmode(3200) emu.limitframerate(false)
  local b, frames = memory.readbyte, 0
  local function step(v)
    local pad = {} for k = 1, 12 do pad['P1 '..keys[k]] = math.floor(v / 2^(16-k)) % 2 == 1 end
    joypad.set(pad) emu.frameadvance()
    frames = frames + 1 if frames % 60 == 0 then put('alive.txt', frames) end
  end
  put('alive.txt', 0)
  for try = 1, 5 do savestate.load(job.state, true) if b(0x124) == job.map and b(0x1012) == job.driver and b(0x148) > 0 then break end emu.frameadvance() end
  assert(b(0x124) == job.map and b(0x1012) == job.driver and b(0x148) > 0, 'the state of the countdown could not be loaded')

  -- plan.txt: a line for every pattern: the frame from which it is played, the frames at which a state is kept for later ones, and its buttons from there on
  local kept, out = {[0] = memorysavestate.savecorestate()}, assert(io.open(JOB..'/go.bin', 'wb'))
  for line in io.lines(JOB..'/plan.txt') do
    local from, keep, words = line:match('^(%d+);([%d,]*);([%d,]*)$')
    from = tonumber(from)
    for at, state in pairs(kept) do if at > from then memorysavestate.removestate(state) kept[at] = nil end end
    memorysavestate.loadcorestate(kept[from])
    local wanted, at = {}, from
    for n in keep:gmatch('%d+') do wanted[tonumber(n)] = true end
    for v in words:gmatch('%d+') do
      step(tonumber(v)) at = at + 1
      if wanted[at] then kept[at] = memorysavestate.savecorestate() end
    end
    local hash = memory.hash_region(0, 131072, 'WRAM'):gsub('%x%x', function(h) return string.char(tonumber(h, 16)) end)
    out:write(memory.read_bytes_as_binary_string(0x1000, 256, 'WRAM'), hash)
  end
  out:close()
end)
put('status.txt', ok and 'done' or 'error: '..tostring(err))
client.exit()
