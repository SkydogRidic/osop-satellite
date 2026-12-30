#include <cstring>
#include <stdexcept>
#include <endian.h>

#include "contest_message.hh"
#include "timestamp.hh"

using namespace std;

namespace {
uint64_t get_header_field( const size_t n, const string & str )
{
  if ( str.size() < ( n + 1 ) * sizeof( uint64_t ) ) {
    throw runtime_error( "contest message too small to contain header" );
  }

  uint64_t network_order = 0;
  memcpy( &network_order,
          str.data() + n * sizeof( uint64_t ),
          sizeof( network_order ) );
  return be64toh( network_order );
}

string put_header_field( const uint64_t value )
{
  const uint64_t network_order = htobe64( value );
  return string( reinterpret_cast<const char *>( &network_order ),
                 sizeof( network_order ) );
}
}

ContestMessage::Header::Header( const uint64_t sequence_number,
                                const uint64_t transmission_id,
                                const uint16_t path_id )
  : magic( ContestMessage::MAGIC ),
    version( ContestMessage::VERSION ),
    message_type( static_cast<uint64_t>( ContestMessage::MessageType::Data ) ),
    sequence_number( sequence_number ),
    transmission_id( transmission_id ),
    path_id( path_id ),
    send_timestamp( UINT64_MAX ),
    ack_sequence_number( NO_SEQUENCE_NUMBER ),
    ack_send_timestamp( UINT64_MAX ),
    ack_recv_timestamp( UINT64_MAX ),
    ack_payload_length( UINT64_MAX ),
    ack_resume_sequence( 0 ),
    ack_bitmap( 0 )
{}

ContestMessage::Header::Header( const string & str )
  : magic( get_header_field( 0, str ) ),
    version( get_header_field( 1, str ) ),
    message_type( get_header_field( 2, str ) ),
    sequence_number( get_header_field( 3, str ) ),
    transmission_id( get_header_field( 4, str ) ),
    path_id( get_header_field( 5, str ) ),
    send_timestamp( get_header_field( 6, str ) ),
    ack_sequence_number( get_header_field( 7, str ) ),
    ack_send_timestamp( get_header_field( 8, str ) ),
    ack_recv_timestamp( get_header_field( 9, str ) ),
    ack_payload_length( get_header_field( 10, str ) ),
    ack_resume_sequence( 0 ),
    ack_bitmap( get_header_field( 11, str ) )
{
  if ( message_type == static_cast<uint64_t>( MessageType::Ack ) ) {
    ack_resume_sequence = ack_payload_length >> 16;
    ack_payload_length &= 0xffff;
  }
  if ( magic != ContestMessage::MAGIC ) {
    throw runtime_error( "invalid contest message magic" );
  }
  if ( version != ContestMessage::VERSION ) {
    throw runtime_error( "unsupported contest message version" );
  }
  if ( str.size() < ContestMessage::WIRE_HEADER_SIZE ) {
    throw runtime_error( "contest message has an incomplete header" );
  }
}

string ContestMessage::Header::to_string() const
{
  return put_header_field( magic )
    + put_header_field( version )
    + put_header_field( message_type )
    + put_header_field( sequence_number )
    + put_header_field( transmission_id )
    + put_header_field( path_id )
    + put_header_field( send_timestamp )
    + put_header_field( ack_sequence_number )
    + put_header_field( ack_send_timestamp )
    + put_header_field( ack_recv_timestamp )
    + put_header_field( ack_payload_length | ( ack_resume_sequence << 16 ) )
    + put_header_field( ack_bitmap );
}

ContestMessage::ContestMessage( const uint64_t sequence_number,
                                const uint64_t transmission_id,
                                const uint16_t path_id,
                                const string & s_payload )
  : header( sequence_number, transmission_id, path_id ),
    payload( s_payload )
{
  if ( WIRE_HEADER_SIZE + payload.size() > MAX_DATAGRAM_SIZE ) {
    throw runtime_error( "contest message exceeds the experiment MTU" );
  }
}

ContestMessage::ContestMessage( const uint64_t sequence_number,
                                const string & s_payload )
  : ContestMessage( sequence_number, 0, 0, s_payload )
{}

ContestMessage::ContestMessage( const string & str )
  : header( str ),
    payload( str.begin() + WIRE_HEADER_SIZE, str.end() )
{}

void ContestMessage::set_send_timestamp()
{
  header.send_timestamp = timestamp_ms();
}

string ContestMessage::to_string() const
{
  return header.to_string() + payload;
}

void ContestMessage::transform_into_ack( const uint64_t ack_sequence_number,
                                         const uint64_t ack_send_timestamp,
                                         const uint64_t recv_timestamp,
                                         const uint64_t bitmap )
{
  header.message_type = static_cast<uint64_t>( MessageType::Ack );
  // Echo the triggering packet and its attempt, independently of the cumulative ACK.
  header.ack_sequence_number = ack_sequence_number;
  header.ack_send_timestamp = ack_send_timestamp;
  header.ack_recv_timestamp = recv_timestamp;
  header.ack_payload_length = payload.length();
  header.ack_bitmap = bitmap;
  payload.clear();
  header.send_timestamp = timestamp_ms();
}

bool ContestMessage::is_ack() const
{
  return header.message_type == static_cast<uint64_t>( MessageType::Ack );
}

bool ContestMessage::is_data() const
{
  return header.message_type == static_cast<uint64_t>( MessageType::Data );
}
