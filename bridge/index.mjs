// Bananas Discord bridge.
// Started by the Python app; never run it by hand. It handles everything Discord:
// slash commands, joining voice, hearing each speaker separately (including Discord's
// end-to-end voice encryption, DAVE), posting messages and playing Bananas' voice.
// It talks to Python with one JSON object per line on stdin/stdout. Logs go to stderr.

import { createInterface } from 'node:readline';
import { PassThrough } from 'node:stream';
import {
  ChannelType, Client, Events, GatewayIntentBits, MessageFlags, PermissionFlagsBits, SlashCommandBuilder,
} from 'discord.js';
import {
  AudioPlayerStatus, EndBehaviorType, NoSubscriberBehavior, StreamType, VoiceConnectionStatus,
  createAudioPlayer, createAudioResource, entersState, getVoiceConnection, joinVoiceChannel,
} from '@discordjs/voice';
import prism from 'prism-media';

const TOKEN = process.env.DISCORD_TOKEN;
// Servers allowed to use Bananas (comma-separated IDs in .env). Meeting data is private, so with no
// list Bananas only answers while it is in exactly one server.
const ALLOWED_SERVERS = (process.env.BANANAS_SERVERS || '').split(',').map((s) => s.trim()).filter(Boolean);
function serverAllowed(guildId) {
  if (!guildId) return false;
  if (ALLOWED_SERVERS.length) return ALLOWED_SERVERS.includes(guildId);
  return client.guilds.cache.size <= 1;
}
const TEXT_CHANNEL_NAME = (process.env.BANANAS_TEXT_CHANNEL || 'bananas').replace(/^#/, '');
const SILENCE_MS = Number(process.env.BANANAS_SILENCE_MS || 700);
const MAX_UTTERANCE_S = Number(process.env.BANANAS_MAX_UTTERANCE_S || 20);

const send = (obj) => process.stdout.write(JSON.stringify(obj) + '\n');
const log = (...args) => process.stderr.write(`[bridge] ${args.join(' ')}\n`);

if (!TOKEN) {
  send({ type: 'fatal', error: 'DISCORD_TOKEN is not set. Add it to the .env file.' });
  process.exit(1);
}

const client = new Client({
  intents: [GatewayIntentBits.Guilds, GatewayIntentBits.GuildVoiceStates],
});

// ------------------------------------------------------------------ slash commands
const command = new SlashCommandBuilder()
  .setName('bananas')
  .setDescription('Bananas, your meeting co-founder')
  .addSubcommand((s) => s.setName('join').setDescription('Join your voice channel and start listening'))
  .addSubcommand((s) => s.setName('leave').setDescription('Leave the call and write the minutes'))
  .addSubcommand((s) => s.setName('ask').setDescription('Ask Bananas a question out loud')
    .addStringOption((o) => o.setName('question').setDescription('Your question').setRequired(true)))
  .addSubcommand((s) => s.setName('view').setDescription("Bananas shares its view on what's been discussed"))
  .addSubcommand((s) => s.setName('stop').setDescription('Stop Bananas talking'))
  .addSubcommand((s) => s.setName('transcript').setDescription('Show or hide the live transcript in this channel')
    .addStringOption((o) => o.setName('mode').setDescription('on or off (leave empty to see the current setting)')
      .addChoices({ name: 'on', value: 'on' }, { name: 'off', value: 'off' })))
  .addSubcommand((s) => s.setName('actions').setDescription('List open action items from all meetings'))
  .addSubcommand((s) => s.setName('minutes').setDescription('Write minutes for meetings that are still waiting'));

const pending = new Map(); // request id -> interaction
let reqCounter = 0;

// ------------------------------------------------------------------ meeting state
let active = null; // { guildId, voiceChannelId, textChannelId, connection, player }
const listening = new Set(); // user ids with an open receive stream

function displayName(member) {
  return member?.displayName || member?.user?.globalName || member?.user?.username || 'Someone';
}

function membersOf(channel) {
  return [...channel.members.values()]
    .filter((m) => !m.user.bot)
    .map((m) => ({ id: m.id, name: displayName(m) }));
}

function findTextChannel(guild, fallbackId) {
  const byName = guild.channels.cache.find(
    (c) => c.type === ChannelType.GuildText && c.name.toLowerCase() === TEXT_CHANNEL_NAME.toLowerCase(),
  );
  return byName?.id || fallbackId;
}

// 48 kHz stereo s16le -> 16 kHz mono s16le (average channels, then average every 3 samples)
function toWhisperPcm(buf) {
  const frames = Math.floor(buf.length / 4);
  const outLen = Math.floor(frames / 3);
  const out = Buffer.alloc(outLen * 2);
  for (let i = 0; i < outLen; i++) {
    let sum = 0;
    for (let k = 0; k < 3; k++) {
      const f = (i * 3 + k) * 4;
      sum += buf.readInt16LE(f) + buf.readInt16LE(f + 2);
    }
    out.writeInt16LE(Math.max(-32768, Math.min(32767, Math.round(sum / 6))), i * 2);
  }
  return out;
}

function listenTo(userId) {
  if (!active || listening.has(userId)) return;
  const guild = client.guilds.cache.get(active.guildId);
  const member = guild?.members.cache.get(userId);
  if (member?.user.bot) return;
  listening.add(userId);

  const opus = active.connection.receiver.subscribe(userId, {
    end: { behavior: EndBehaviorType.AfterSilence, duration: SILENCE_MS },
  });
  const decoder = new prism.opus.Decoder({ rate: 48000, channels: 2, frameSize: 960 });
  const chunks = [];
  let bytes = 0;
  let startedAt = Date.now();
  const maxBytes = MAX_UTTERANCE_S * 48000 * 4;

  const flush = () => {
    if (bytes === 0) return;
    const pcm = toWhisperPcm(Buffer.concat(chunks));
    chunks.length = 0;
    bytes = 0;
    send({
      type: 'utterance',
      user: { id: userId, name: displayName(member) },
      start_ms: startedAt,
      end_ms: Date.now(),
      pcm_b64: pcm.toString('base64'),
    });
    startedAt = Date.now();
  };

  decoder.on('data', (d) => {
    chunks.push(d);
    bytes += d.length;
    if (bytes >= maxBytes) flush();
  });
  const done = () => {
    flush();
    listening.delete(userId);
  };
  decoder.on('end', done);
  decoder.on('error', (e) => { log('decode error', e.message); done(); });
  opus.on('error', (e) => { log('receive error', e.message); });
  opus.pipe(decoder);
}

// ------------------------------------------------------------------ playback
const streams = new Map(); // answer id -> PassThrough

function playStart(id) {
  if (!active) return;
  const stream = new PassThrough({ highWaterMark: 1 << 22 });
  streams.set(id, stream);
  const resource = createAudioResource(stream, { inputType: StreamType.Raw });
  active.player.play(resource);
}

function stopAudio() {
  for (const s of streams.values()) s.end();
  streams.clear();
  active?.player.stop(true);
}

// ------------------------------------------------------------------ join / leave
async function join(interaction) {
  const member = interaction.member;
  const voice = member?.voice?.channel;
  if (!voice) return { error: 'Join a voice channel first, then run /bananas join.' };
  if (active && active.voiceChannelId === voice.id) return { error: "I'm already in your channel." };
  if (active) await leave();

  // Without these Discord never answers the join, which only shows up as a timeout ("operation was aborted").
  const perms = voice.permissionsFor(voice.guild.members.me);
  const missing = ['ViewChannel', 'Connect', 'Speak'].filter((p) => !perms?.has(PermissionFlagsBits[p]));
  if (missing.length) {
    return { error: `I can't join **${voice.name}**: I'm missing the ${missing.join(', ')} permission there. Give the Bananas role those permissions in the channel settings, or use another voice channel.` };
  }
  if (voice.full && !perms.has(PermissionFlagsBits.MoveMembers)) return { error: `**${voice.name}** is full.` };

  const connection = joinVoiceChannel({
    channelId: voice.id,
    guildId: voice.guild.id,
    adapterCreator: voice.guild.voiceAdapterCreator,
    selfDeaf: false,
    selfMute: false,
  });
  try {
    await entersState(connection, VoiceConnectionStatus.Ready, 20_000);
  } catch (e) {
    const stuck = connection.state.status;
    log('voice join timed out in state', stuck);
    connection.destroy();
    return { error: `Couldn't connect to voice (stuck at "${stuck}"): ${e.message}. Try /bananas join again.` };
  }
  const player = createAudioPlayer({ behaviors: { noSubscriber: NoSubscriberBehavior.Play } });
  connection.subscribe(player);
  player.on(AudioPlayerStatus.Idle, () => send({ type: 'playback_idle' }));
  player.on('error', (e) => log('player error', e.message));

  active = {
    guildId: voice.guild.id,
    voiceChannelId: voice.id,
    textChannelId: findTextChannel(voice.guild, interaction.channelId),
    connection,
    player,
  };
  connection.receiver.speaking.on('start', (userId) => listenTo(userId));
  connection.on(VoiceConnectionStatus.Disconnected, async () => {
    try {
      await Promise.race([
        entersState(connection, VoiceConnectionStatus.Signalling, 5_000),
        entersState(connection, VoiceConnectionStatus.Connecting, 5_000),
      ]);
    } catch {
      log('disconnected from voice');
      await leave();
      send({ type: 'left', reason: 'disconnected' });
    }
  });

  return {
    guild_id: voice.guild.id,
    guild_name: voice.guild.name,
    voice_channel: { id: voice.id, name: voice.name },
    text_channel_id: active.textChannelId,
    members: membersOf(voice),
  };
}

async function leave() {
  if (!active) return false;
  stopAudio();
  getVoiceConnection(active.guildId)?.destroy();
  active = null;
  listening.clear();
  return true;
}

// ------------------------------------------------------------------ Discord events
client.once(Events.ClientReady, async (c) => {
  try {
    for (const guild of c.guilds.cache.values()) {
      await guild.commands.set([command.toJSON()]);
    }
  } catch (e) {
    log('could not register slash commands', e.message);
  }
  send({ type: 'ready', user: { id: c.user.id, name: c.user.username }, guilds: c.guilds.cache.map((g) => g.name) });
});

client.on(Events.GuildCreate, (guild) => guild.commands.set([command.toJSON()]).catch(() => {}));

client.on(Events.InteractionCreate, async (interaction) => {
  if (!interaction.isChatInputCommand() || interaction.commandName !== 'bananas') return;
  if (!serverAllowed(interaction.guildId)) {
    log('command refused in server', interaction.guildId);
    await interaction.reply({
      content: 'Bananas is not enabled in this server. Its owner can add this server ID to BANANAS_SERVERS in .env.',
      flags: MessageFlags.Ephemeral,
    }).catch(() => {});
    return;
  }
  const sub = interaction.options.getSubcommand();
  const req = `r${++reqCounter}`;
  try {
    await interaction.deferReply();
  } catch (e) {
    log('defer failed', e.message);
    return;
  }
  pending.set(req, interaction);
  setTimeout(() => pending.delete(req), 14 * 60 * 1000);
  const user = { id: interaction.user.id, name: displayName(interaction.member) };

  if (sub === 'join') {
    const result = await join(interaction);
    if (result.error) {
      await interaction.editReply(result.error).catch(() => {});
      pending.delete(req);
      return;
    }
    send({ type: 'joined', req, user, ...result });
    return;
  }
  if (sub === 'leave' && !active) {
    await interaction.editReply("I'm not in a call.").catch(() => {});
    pending.delete(req);
    return;
  }
  send({
    type: 'command', req, name: sub, user,
    args: {
      question: interaction.options.getString('question') || '',
      mode: interaction.options.getString('mode') || '',
    },
    channel_id: interaction.channelId,
  });
});

client.on(Events.VoiceStateUpdate, (oldState, newState) => {
  if (!active) return;
  const touched = [oldState.channelId, newState.channelId].includes(active.voiceChannelId);
  if (!touched) return;
  const channel = client.channels.cache.get(active.voiceChannelId);
  if (!channel) return;
  const members = membersOf(channel);
  send({ type: 'members', members });
  if (members.length === 0) send({ type: 'channel_empty' });
});

// ------------------------------------------------------------------ messages from Python
async function postText(channelId, text) {
  const channel = await client.channels.fetch(channelId).catch(() => null);
  if (!channel?.isTextBased()) return;
  for (const part of splitMessage(text)) {
    await channel.send({ content: part, flags: MessageFlags.SuppressEmbeds, allowedMentions: { parse: [] } })
      .catch((e) => log('send failed', e.message));
  }
}

function splitMessage(text, limit = 1900) {
  const parts = [];
  let rest = text;
  while (rest.length > limit) {
    let cut = rest.lastIndexOf('\n', limit);
    if (cut < limit / 2) cut = rest.lastIndexOf(' ', limit);
    if (cut < limit / 2) cut = limit;
    parts.push(rest.slice(0, cut));
    rest = rest.slice(cut).replace(/^\s+/, '');
  }
  if (rest) parts.push(rest);
  return parts;
}

const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', async (line) => {
  let msg;
  try { msg = JSON.parse(line); } catch { return; }
  try {
    switch (msg.type) {
      case 'reply': {
        const interaction = pending.get(msg.req);
        if (!interaction) break;
        const parts = splitMessage(msg.text || '...');
        await interaction.editReply({ content: parts[0], allowedMentions: { parse: [] } });
        for (const p of parts.slice(1)) await interaction.followUp({ content: p, allowedMentions: { parse: [] } });
        if (msg.final !== false) pending.delete(msg.req);
        break;
      }
      case 'post':
        await postText(msg.channel_id || active?.textChannelId, msg.text);
        break;
      case 'play_start':
        playStart(msg.id);
        break;
      case 'play_chunk':
        streams.get(msg.id)?.write(Buffer.from(msg.pcm_b64, 'base64'));
        break;
      case 'play_end':
        streams.get(msg.id)?.end();
        streams.delete(msg.id);
        break;
      case 'stop_audio':
        stopAudio();
        break;
      case 'leave':
        await leave();
        send({ type: 'left', reason: 'requested' });
        break;
      case 'shutdown':
        await leave();
        await client.destroy();
        process.exit(0);
        break;
      default:
        break;
    }
  } catch (e) {
    log('error handling', msg.type, e.message);
  }
});
rl.on('close', async () => { await leave(); process.exit(0); });

client.login(TOKEN).catch((e) => {
  send({ type: 'fatal', error: `Discord login failed: ${e.message}. Check DISCORD_TOKEN in .env.` });
  process.exit(1);
});
